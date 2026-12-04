"""Panel de administración (solo rol admin): usuarios, calendario,
base de conocimiento y proveedor de IA."""
import json
import mimetypes
import re
from datetime import date, time, timedelta
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse, HTMLResponse, Response
from sqlmodel import Session, select

from .. import appsettings, logs, permisos, sesiones
from ..auth import (es_ultimo_superadmin, permiso, puede_editar_rol, exigir_administrable, hash_password,
                    puede_administrar, puede_asignar_rol,
                    permiso_alguno, require_superadmin, roles_asignables, validate_password, desbloquear)
from ..database import get_session, release
from ..models import (
    User, OperativeRole, CalendarEvent, EventCategory,
    KBDocument, KBChunk, ChatSuggestion, Setting, MailLog, now,
    documentos_vigentes, eventos_vigentes, KBArchivo,
)
from ..services import ai
from ..services.documents import etiqueta, extract_text, is_allowed, max_bytes, tipos
from ..services.mailer import send_email
from ..services.user_import import import_users, normalize_orole, normalize_role
from ..templating import cop as cop_fmt
from ..templating import render

router = APIRouter(prefix="/admin")

# Límites de adjuntos en el mailing (los proveedores SMTP suelen rechazar > ~20 MB)


# --------------------------------------------------------------------------- #
# Dashboard admin
# --------------------------------------------------------------------------- #
@router.get("")
def dashboard(request: Request, user: User = Depends(permiso("admin_panel", "ver")),
              session: Session = Depends(get_session)):
    """Control → Panel: operación de HOY (agenda, correo diario, usuarios, base de
    conocimiento y errores). Cálculos en services/panel.py."""
    from ..services import panel
    return render(request, "admin/dashboard.html", user=user, p=panel.resumen(session))


# --------------------------------------------------------------------------- #
# Usuarios
# --------------------------------------------------------------------------- #
def _err(msg: str) -> RedirectResponse:
    return RedirectResponse(f"/admin/usuarios?err={quote(msg)}", status_code=303)


def _ok(msg: str) -> RedirectResponse:
    return RedirectResponse(f"/admin/usuarios?ok={quote(msg)}", status_code=303)


def _users_page(request: Request, user: User, session: Session, eliminados: int = 0,
                form: Optional[dict] = None, errores: Optional[dict] = None):
    """Pantalla de Usuarios. Con `form`/`errores` vuelve a mostrar lo que se
    escribió al crear, con el error junto a cada campo (no se pierde nada)."""
    # Solo se listan los usuarios que el actor puede administrar (su rol y los de
    # menor rango), más él mismo. Más recientes primero.
    todos = [u for u in session.exec(select(User).order_by(User.created_at.desc(), User.id.desc())).all()
             if u.id == user.id or puede_administrar(user, u)]
    # Los eliminados (borrado lógico) solo los ve y restaura el Superadministrador;
    # para los demás roles eliminar es transparente.
    # Ver y restaurar eliminados: exclusivo del Superadministrador (rol 1, mayor rango).
    es_super = permisos.es_superadmin(user.rol_id)
    borrados = [u for u in todos if u.deleted_at is not None] if es_super else []
    eliminados = int(bool(eliminados and es_super))
    users = borrados if eliminados else [u for u in todos if u.deleted_at is None]
    from ..auth import minutos_restantes
    bloqueadas = {u.id: u.login_bloqueado_hasta for u in users if minutos_restantes(u)}
    resp = render(request, "admin/users.html", user=user, users=users, bloqueadas=bloqueadas,
                  roles=roles_asignables(user), role_label={c: r["nombre"] for c, r in permisos.roles().items()},
                  oroles=list(OperativeRole), eliminados=bool(eliminados), n_eliminados=len(borrados),
                  form=form or {}, errores=errores or {})
    if errores:
        resp.status_code = 422
    return resp


@router.get("/usuarios")
def users_list(request: Request, eliminados: int = 0,
               user: User = Depends(permiso("admin_usuarios", "ver")),
               session: Session = Depends(get_session)):
    return _users_page(request, user, session, eliminados)


@router.post("/usuarios/crear")
def users_create(request: Request, email: str = Form(""), full_name: str = Form(""),
                 password: str = Form(""), role: str = Form("3"),
                 operative_role: str = Form("gestor"),
                 user: User = Depends(permiso("admin_usuarios", "crear")), session: Session = Depends(get_session)):
    email = email.strip().lower()
    full_name = " ".join(full_name.split())
    new_role = normalize_role(role)
    if not puede_asignar_rol(user, new_role):
        logs.warn("acceso.rol", "AUTH-003", f"Usuario {user.id} intentó crear un usuario con rol {new_role}")
        raise HTTPException(status_code=403, detail="No puedes asignar ese rol")
    errores = {}
    if not email or "@" not in email:
        errores["email"] = "Escribe un correo válido."
    if not full_name:
        errores["full_name"] = "El nombre es obligatorio."
    err = validate_password(password)
    if err:
        errores["password"] = err
    existente = session.exec(select(User).where(User.email == email)).first() if email else None
    if existente is not None:
        errores["email"] = ("Ese correo pertenece a un usuario eliminado: un Superadministrador puede restaurarlo."
                            if existente.deleted_at is not None else
                            f"Ya hay un usuario registrado con el correo {email}.")
    if errores:
        # La contraseña no se devuelve a la pantalla (nunca se reimprime).
        form = {"email": email, "full_name": full_name, "role": new_role, "operative_role": operative_role}
        return _users_page(request, user, session, form=form, errores=errores)
    session.add(User(email=email, full_name=full_name,
                     password_hash=hash_password(password),
                     rol_id=new_role,
                     operative_role=normalize_orole(operative_role)))
    session.commit()
    return _ok(f"Usuario {full_name} creado como {permisos.nombre(new_role)}. "
               "Comparte la contraseña por un canal seguro.")


@router.post("/usuarios/importar")
async def users_import(file: UploadFile = File(...), user: User = Depends(permiso("admin_usuarios", "crear")),
                       session: Session = Depends(get_session)):
    """Carga masiva desde CSV o XLSX con columnas: email, full_name, role,
    operative_role, password. Cada fila se valida por separado (correo válido y no
    existente, nombre, rol y rol operativo existentes, rol que el actor puede
    asignar, contraseña según la política); las rechazadas se ofrecen en un Excel
    con su observación."""
    from ..services.user_import import (ArchivoInvalido, guardar_reporte, import_users, limites,
                                        validar_y_leer_numerado)
    raw = await file.read(limites()[0] + 1)       # nunca se lee más del límite
    try:
        rows = validar_y_leer_numerado(file.filename or "", raw)
    except ArchivoInvalido as exc:
        logs.warn("usuarios", "USR-005", f"Usuario {user.id} intentó importar un archivo inválido "
                  f"({(file.filename or '')[:60]}): {exc}")
        return _err(f"No se importó nada: {exc}")
    creados, rechazados = import_users(session, rows, set(roles_asignables(user)))
    logs.info("usuarios", "USR-006", f"Usuario {user.id} importó {creados} usuario(s); "
              f"{len(rechazados)} fila(s) rechazada(s)")
    msg = f"{creados} usuario(s) creado(s)"
    if not rechazados:
        return _ok(msg + ".")
    token = guardar_reporte(user.id, rechazados)
    msg += f", {len(rechazados)} fila(s) rechazada(s): descarga el detalle."
    return RedirectResponse(f"/admin/usuarios?ok={quote(msg)}&rechazos={token}", status_code=303)


@router.get("/usuarios/importar/rechazados/{token}")
def users_import_report(token: str, user: User = Depends(permiso("admin_usuarios", "crear"))):
    """Excel con las filas rechazadas de la última carga (solo quien la hizo, 30 min)."""
    from ..services.user_import import obtener_reporte
    data = obtener_reporte(token, user.id)
    if data is None:
        return _err("El detalle de rechazados ya no está disponible: vuelve a cargar el archivo.")
    from fastapi.responses import Response
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="usuarios-rechazados.xlsx"'})


@router.post("/usuarios/{uid}/reset")
def users_reset(uid: int, password: str = Form(""),
                user: User = Depends(permiso("admin_usuarios", "editar")), session: Session = Depends(get_session)):
    u = exigir_administrable(user, session.get(User, uid), "restablecer la contraseña")
    err = validate_password(password)
    if err:
        return _err(err)
    u.password_hash = hash_password(password)
    desbloquear(u)                         # contraseña nueva: la cuenta queda desbloqueada
    session.add(u)
    session.commit()
    logs.info("usuarios", "USR-003", f"Usuario {user.id} asignó una contraseña nueva al usuario {u.id}")
    sesiones.cerrar_de_usuario(session, u.id, "contrasena_restablecida")   # la contraseña anterior deja de servir
    return _ok(f"Contraseña de {u.full_name or u.email} actualizada. Compártela por un canal seguro "
               "y pídele cambiarla en su Perfil.")


@router.post("/usuarios/{uid}/correo")
def users_email(uid: int, email: str = Form(""), user: User = Depends(permiso("admin_usuarios", "editar")),
                session: Session = Depends(get_session)):
    """Cambia el correo (usuario de ingreso) de un usuario que el actor puede
    administrar: formato válido y sin uso por otro usuario, incluidos eliminados."""
    from ..services.user_import import CORREO_RE
    if uid == user.id:
        return _err("Tu propio correo lo cambia otro administrador.")
    u = exigir_administrable(user, session.get(User, uid), "cambiar el correo")
    nuevo = email.strip().lower()
    if not CORREO_RE.match(nuevo):
        return _err(f"Correo inválido: {nuevo or '(vacío)'}")
    if nuevo == u.email:
        return _ok("El correo no cambió.")
    otro = session.exec(select(User).where(User.email == nuevo)).first()
    if otro is not None:
        return _err("Ese correo pertenece a un usuario eliminado." if otro.deleted_at is not None
                    else f"Ya hay un usuario registrado con el correo {nuevo}.")
    anterior = u.email
    u.email = nuevo
    session.add(u)
    session.commit()
    logs.info("usuarios", "USR-007", f"Usuario {user.id} cambió el correo del usuario {u.id} "
              f"({anterior} -> {nuevo})")
    return _ok(f"Correo de {u.full_name or nuevo} actualizado a {nuevo}. Desde ahora ingresa con ese correo.")


@router.post("/usuarios/{uid}/desbloquear")
def users_unlock(uid: int, user: User = Depends(permiso("admin_usuarios", "editar")),
                 session: Session = Depends(get_session)):
    """Quita el bloqueo por intentos fallidos de inicio de sesión."""
    u = exigir_administrable(user, session.get(User, uid), "desbloquear")
    desbloquear(u)
    session.add(u)
    session.commit()
    logs.info("usuarios", "AUTH-009", f"Usuario {user.id} desbloqueó al usuario {u.id}")
    return _ok(f"Cuenta de {u.full_name or u.email} desbloqueada.")


@router.post("/usuarios/{uid}/rol")
def users_role(uid: int, role: str = Form(""), operative_role: str = Form(""),
               user: User = Depends(permiso("admin_usuarios", "editar")), session: Session = Depends(get_session)):
    """Cambia el rol y el rol operativo de un usuario de nivel mayor al del actor.
    El rol destino también debe ser de nivel mayor (sin escalamiento).

    Sobre sí mismo: solo puede BAJAR de nivel (ej. Administrador → Colaborador o
    un rol de nivel 4+), nunca subir, y el último Superadministrador activo no se
    puede bajar. Pierde de inmediato los permisos del rol anterior."""
    if uid == user.id and role:
        new_role = normalize_role(role)
        if not puede_asignar_rol(user, new_role):           # nivel destino > nivel propio
            logs.warn("acceso.rol", "AUTH-003", f"Usuario {user.id} intentó cambiarse a sí mismo "
                      f"al rol {new_role} (nivel {permisos.nivel(new_role)})")
            raise HTTPException(status_code=403, detail="Solo puedes cambiarte a un rol de menor privilegio")
        if es_ultimo_superadmin(session, user):
            return _err("Eres el último Superadministrador activo: no puedes bajarte de rol")
        user_db = session.get(User, user.id)
        anterior = user_db.rol_id
        user_db.rol_id = new_role
        session.add(user_db)
        session.commit()
        logs.info("roles", "ROL-004", f"Usuario {user.id} se cambió a sí mismo de {anterior} a {new_role}")
        return RedirectResponse("/?ok=" + quote(f"Tu rol ahora es {permisos.nombre(new_role)}"), status_code=303)
    u = exigir_administrable(user, session.get(User, uid), "cambiar el rol")
    if role:
        new_role = normalize_role(role)
        if not puede_asignar_rol(user, new_role):
            logs.warn("acceso.rol", "AUTH-003", f"Usuario {user.id} intentó asignar el rol "
                      f"{new_role} al usuario {u.id}")
            raise HTTPException(status_code=403, detail="No puedes asignar ese rol")
        u.rol_id = new_role
    if operative_role:
        u.operative_role = normalize_orole(operative_role)
    session.add(u)
    session.commit()
    return RedirectResponse("/admin/usuarios?ok=Rol actualizado", status_code=303)


@router.post("/usuarios/{uid}/toggle")
def users_toggle(uid: int, user: User = Depends(permiso("admin_usuarios", "editar")),
                 session: Session = Depends(get_session)):
    u = exigir_administrable(user, session.get(User, uid), "activar o desactivar")
    if u.is_active and es_ultimo_superadmin(session, u):
        return _err("No se puede desactivar al último Superadministrador activo")
    u.is_active = not u.is_active
    session.add(u)
    session.commit()
    logs.info("usuarios", "USR-004", f"Usuario {user.id} {'activó' if u.is_active else 'desactivó'} al usuario {u.id}")
    if not u.is_active:
        sesiones.cerrar_de_usuario(session, u.id, "usuario_inactivo")
    return _ok(f"{u.full_name or u.email}: acceso {'activado: ya puede ingresar' if u.is_active else 'desactivado: ya no puede ingresar'}")


@router.post("/usuarios/{uid}/ia-toggle")
def users_ia_toggle(uid: int, user: User = Depends(permiso("admin_usuarios", "editar")),
                    session: Session = Depends(get_session)):
    """Activa/desactiva el uso del asistente de IA para un usuario."""
    u = exigir_administrable(user, session.get(User, uid), "cambiar el acceso a IA")
    u.ai_access = not u.ai_access
    session.add(u)
    session.commit()
    return _ok(f"{u.full_name or u.email}: asistente de IA {'permitido' if u.ai_access else 'bloqueado'}")


@router.post("/usuarios/{uid}/borrar")
def users_delete(uid: int, user: User = Depends(permiso("admin_usuarios", "eliminar")),
                 session: Session = Depends(get_session)):
    """Borrado LÓGICO: marca deleted_at y desactiva la cuenta. No borra nada:
    se conservan su historial del asistente, su consumo de IA, sus
    notificaciones y la autoría de eventos y documentos. Se puede restaurar."""
    u = exigir_administrable(user, session.get(User, uid), "eliminar")
    if u.deleted_at is not None:
        return _ok(f"{u.full_name or u.email} ya estaba eliminado")
    if es_ultimo_superadmin(session, u):
        return _err("No se puede eliminar al último Superadministrador activo")
    u.deleted_at = now()
    u.is_active = False
    session.add(u)
    session.commit()
    logs.info("usuarios", "USR-001", f"Usuario {user.id} eliminó (borrado lógico) al usuario {u.id}")
    sesiones.cerrar_de_usuario(session, u.id, "usuario_eliminado")
    if permisos.es_superadmin(user.rol_id):
        return _ok(f"{u.full_name or u.email} fue eliminado. Puedes restaurarlo desde “Eliminados”.")
    return _ok(f"{u.full_name or u.email} fue eliminado.")


@router.post("/usuarios/restaurar")
def users_restore(ids: list[int] = Form(default=[]), user: User = Depends(require_superadmin),
                  session: Session = Depends(get_session)):
    """Deshace el borrado lógico de los usuarios marcados (solo Superadministrador).
    Quedan INACTIVOS: se activan aparte, a propósito."""
    nombres = []
    for uid in sorted(set(ids)):
        u = session.get(User, uid)
        if u is None or u.deleted_at is None:
            continue
        u.deleted_at = None
        session.add(u)
        nombres.append(u.full_name or u.email)
        logs.info("usuarios", "USR-002", f"Usuario {user.id} restauró al usuario {u.id}")
    session.commit()
    if not nombres:
        return RedirectResponse("/admin/usuarios?eliminados=1&err=" + quote("Marca al menos un usuario para restaurar"),
                                status_code=303)
    return _ok(f"{len(nombres)} usuario(s) restaurado(s) como inactivos: actívalos cuando corresponda")


# --------------------------------------------------------------------------- #
# Calendario
# --------------------------------------------------------------------------- #
def _contexto_calendario(session: Session, user: User, eliminados: int = 0) -> dict:
    """Datos de la pantalla Calendario y mailing (la usan la página y la vista
    previa de la carga con IA, para que ambas tengan todo lo que pinta la plantilla)."""
    # Estándar del sistema: lo más reciente primero (por fecha del hito).
    events = session.exec(eventos_vigentes().order_by(CalendarEvent.event_date.desc(),
                                                      CalendarEvent.id.desc())).all()
    es_super = permisos.es_superadmin(user.rol_id)     # ver y restaurar eliminados: solo el rol 1
    borrados = session.exec(select(CalendarEvent).where(CalendarEvent.deleted_at != None)  # noqa: E711
                            .order_by(CalendarEvent.deleted_at.desc())).all() if es_super else []
    mails = session.exec(select(MailLog).order_by(MailLog.created_at.desc())).all()[:10]
    # usuarios activos, para elegir destinatarios del mailing (más recientes primero)
    active_users = session.exec(
        select(User).where(User.is_active == True).order_by(User.created_at.desc(), User.id.desc())  # noqa: E712
    ).all()
    return dict(user=user, events=events,
                eliminados=bool(eliminados and es_super), borrados=borrados,
                cats=list(EventCategory), mails=mails, active_users=active_users,
                today=now().date().isoformat(),
                publico={"activo": appsettings.get_bool("calendario_publico_activo"),
                         "url": (appsettings.get("base_url") or "").rstrip("/")
                         + "/calendario/publico/" + (appsettings.get("calendario_publico_clave") or "")},
                mailing_daily_enabled=appsettings.get_bool("mailing_daily_enabled"),
                daily_ids=set(appsettings.get_ids("mailing_daily_recipients")),
                mailing_subject=appsettings.get("mailing_subject"),
                mailing_hora=appsettings.get("mailing_daily_hora"),
                anexos={"tipos": ",".join(tipos("mailing_adjuntos_tipos")),
                        "etiqueta": etiqueta(tipos("mailing_adjuntos_tipos")),
                        "max": appsettings.get_int("mailing_adjuntos_max_archivos"),
                        "mb": appsettings.get_int("mailing_adjuntos_max_mb"),
                        "total": appsettings.get_int("mailing_adjuntos_total_mb")})


@router.get("/calendario")
def cal_admin(request: Request, eliminados: int = 0,
              user: User = Depends(permiso("admin_calendario", "ver")),
              session: Session = Depends(get_session)):
    return render(request, "admin/calendar_admin.html", **_contexto_calendario(session, user, eliminados))


@router.post("/calendario/publico")
def cal_publico(accion: str = Form(""), user: User = Depends(permiso("admin_calendario", "editar")),
                session: Session = Depends(get_session)):
    """Enlace público del calendario (solo lectura, sin sesión): activar,
    desactivar o regenerar (el enlace anterior deja de funcionar). Queda en el
    historial de configuración y en el log."""
    import secrets as _secrets
    destino = "/admin/calendario?{}#enlace-publico"
    if accion == "activar":
        _set_setting(session, "calendario_publico_activo", "true", user.id)
        msg, codigo = "Enlace público activado: quien lo tenga puede ver el calendario sin iniciar sesión", "CAL-003"
    elif accion == "desactivar":
        _set_setting(session, "calendario_publico_activo", "false", user.id)
        msg, codigo = "Enlace público desactivado: ya nadie puede verlo", "CAL-004"
    elif accion == "regenerar":
        _set_setting(session, "calendario_publico_clave", _secrets.token_urlsafe(24), user.id)
        msg, codigo = "Enlace público regenerado: el anterior dejó de funcionar", "CAL-005"
    else:
        return RedirectResponse(destino.format("err=" + quote("Acción no válida")), status_code=303)
    session.commit()
    appsettings.load(session)
    logs.info("calendario", codigo, f"Usuario {user.id}: {msg}")
    return RedirectResponse(destino.format("ok=" + quote(msg)), status_code=303)


@router.post("/calendario/crear")
def cal_create(event_date: str = Form(...), event_time: str = Form(""),
               category: str = Form("mensual"),
               title: str = Form(...), description: str = Form(""),
               user: User = Depends(permiso("admin_calendario", "crear")), session: Session = Depends(get_session)):
    session.add(CalendarEvent(event_date=date.fromisoformat(event_date),
                              event_time=_parse_time(event_time),
                              category=EventCategory(category), title=title,
                              description=description, created_by=user.id))
    session.commit()
    return RedirectResponse("/admin/calendario", status_code=303)


@router.post("/calendario/{eid}/editar")
def cal_edit(eid: int, event_date: str = Form(...), event_time: str = Form(""),
             category: str = Form("mensual"),
             title: str = Form(...), description: str = Form(""),
             user: User = Depends(permiso("admin_calendario", "editar")), session: Session = Depends(get_session)):
    e = session.get(CalendarEvent, eid)
    if e is None or e.deleted_at is not None:
        return RedirectResponse("/admin/calendario?err=" + quote("El hito no existe o fue eliminado"), status_code=303)
    e.event_date = date.fromisoformat(event_date)
    e.event_time = _parse_time(event_time)
    e.category = EventCategory(category)
    e.title = title.strip()
    e.description = description.strip()
    session.add(e)
    session.commit()
    return RedirectResponse("/admin/calendario?ok=" + quote(f"Hito “{e.title}” actualizado"), status_code=303)


@router.post("/calendario/{eid}/borrar")
def cal_delete(eid: int, user: User = Depends(permiso("admin_calendario", "eliminar")),
               session: Session = Depends(get_session)):
    """Borrado LÓGICO: el hito deja de verse en el calendario y en los correos;
    el Superadministrador puede restaurarlo."""
    e = session.get(CalendarEvent, eid)
    if e is not None and e.deleted_at is None:
        e.deleted_at = now()
        session.add(e)
        session.commit()
        logs.info("calendario", "CAL-001", f"Usuario {user.id} eliminó el hito {e.id}")
    return RedirectResponse("/admin/calendario?ok=" + quote("Hito eliminado"), status_code=303)


@router.post("/calendario/borrar-todo")
def cal_delete_all(user: User = Depends(permiso("admin_calendario", "eliminar")),
                   session: Session = Depends(get_session)):
    """Borrado LÓGICO de todos los hitos vigentes (restaurables por el Superadministrador)."""
    events = session.exec(eventos_vigentes()).all()
    ahora = now()
    for e in events:
        e.deleted_at = ahora
        session.add(e)
    session.commit()
    logs.info("calendario", "CAL-001", f"Usuario {user.id} eliminó {len(events)} hito(s) (todos)")
    return RedirectResponse(
        "/admin/calendario?ok=" + quote(f"Se eliminaron {len(events)} hito(s) del calendario"), status_code=303)


@router.post("/calendario/restaurar")
def cal_restore(ids: list[int] = Form(default=[]), user: User = Depends(require_superadmin),
                session: Session = Depends(get_session)):
    """Restaura en lote los hitos marcados (solo Superadministrador)."""
    n = 0
    for eid in set(ids):
        e = session.get(CalendarEvent, eid)
        if e is not None and e.deleted_at is not None:
            e.deleted_at = None
            session.add(e)
            n += 1
    session.commit()
    if not n:
        return RedirectResponse("/admin/calendario?eliminados=1&err=" + quote("Marca al menos un hito para restaurar"),
                                status_code=303)
    logs.info("calendario", "CAL-002", f"Usuario {user.id} restauró {n} hito(s)")
    return RedirectResponse("/admin/calendario?ok=" + quote(f"{n} hito(s) restaurado(s)"), status_code=303)


_MAILINGS_RECIENTES: dict = {}  # huella del envío -> momento (por proceso)


@router.post("/calendario/mailing")
async def cal_mailing(to_all: str = Form(""), recipient_ids: list[int] = Form(default=[]),
                      start: str = Form(""), end: str = Form(""),
                      fmt: str = Form("html"), subject: str = Form(""), note: str = Form(""),
                      files: list[UploadFile] = File(default=[]),
                      user: User = Depends(permiso("admin_calendario", "editar")), session: Session = Depends(get_session)):
    from ..services import calendar_export

    # Determinar qué eventos se envían según el rango de fechas (desde/hasta).
    start = start.strip()
    end = end.strip()
    if not start and not end:
        return RedirectResponse(
            "/admin/calendario?err=Indica al menos una fecha (desde y/o hasta)",
            status_code=303)

    query = eventos_vigentes().order_by(CalendarEvent.event_date)
    try:
        if start:
            start_date = date.fromisoformat(start)
            query = query.where(CalendarEvent.event_date >= start_date)
        if end:
            end_date = date.fromisoformat(end)
            query = query.where(CalendarEvent.event_date <= end_date)
    except Exception:
        return RedirectResponse("/admin/calendario?err=Fecha inválida para el envío",
                                status_code=303)
    events = session.exec(query).all()

    if start and end:
        html_title = f"Calendario XM ISA — {start} a {end}"
    elif start:
        html_title = f"Calendario XM ISA — desde {start}"
    else:
        html_title = f"Calendario XM ISA — hasta {end}"
    if not subject.strip():
        subject = html_title

    # Día único (para el aviso in-app de "Puntos de Control de día").
    single_day = None
    if start and end and start == end:
        single_day = start_date
    elif start and not end:
        single_day = start_date
    elif end and not start:
        single_day = end_date

    # Determinar destinatarios: "Todos" -> todos los activos; si no, los seleccionados.
    if to_all:
        targets = session.exec(select(User).where(User.is_active == True)).all()  # noqa: E712
    elif recipient_ids:
        targets = [u for u in (session.get(User, i) for i in recipient_ids)
                   if u and u.is_active]
    else:
        return RedirectResponse(
            "/admin/calendario?err=Selecciona al menos un usuario (o marca Todos)",
            status_code=303)

    recipients = [u.email for u in targets]
    # Datos ya en memoria: soltar la conexión mientras se leen los adjuntos y se
    # arma el correo (si hace falta otra consulta, toma una conexión corta).
    release(session)

    # Anexos: cantidad, tipo y peso según Configuración → Archivos adjuntos (la
    # pantalla ya valida antes de enviar; aquí se repite: nunca se confía en ella).
    max_n = appsettings.get_int("mailing_adjuntos_max_archivos")
    max_mb, total_mb = appsettings.get_int("mailing_adjuntos_max_mb"), appsettings.get_int("mailing_adjuntos_total_mb")
    exts = tipos("mailing_adjuntos_tipos")
    elegidos = [f for f in files if f is not None and f.filename]
    if len(elegidos) > max_n:
        return RedirectResponse("/admin/calendario?err=" + quote(
            f"Máximo {max_n} anexo(s) por envío; elegiste {len(elegidos)}."), status_code=303)
    attachments = []
    total_bytes = 0
    for f in elegidos:
        name = f.filename or "adjunto"
        if not name.lower().endswith(tuple(exts)):
            return RedirectResponse("/admin/calendario?err=" + quote(
                f"“{name}” no es un tipo permitido. Solo: {etiqueta(exts)}."), status_code=303)
        raw = await f.read(max_mb * 1024 * 1024 + 1)
        if not raw:
            continue
        if len(raw) > max_mb * 1024 * 1024:
            return RedirectResponse("/admin/calendario?err=" + quote(
                f"El anexo “{name}” supera el límite de {max_mb} MB."), status_code=303)
        total_bytes += len(raw)
        if total_bytes > total_mb * 1024 * 1024:
            return RedirectResponse("/admin/calendario?err=" + quote(
                f"Los anexos superan el límite total de {total_mb} MB."), status_code=303)
        mime = f.content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
        attachments.append((name, raw, mime))

    # Formato: Calendario mensual | HTML visual | HTML texto | PDF (adjunto)
    if fmt == "pdf":
        pdf = calendar_export.render_pdf(events, html_title, note=note)
        if pdf:
            html = "<p>Adjunto encontrarás el calendario en formato PDF.</p>"
            attachments.insert(0, ("calendario_xm_isa.pdf", pdf, "application/pdf"))
        else:
            html = calendar_export.render_html_visual(events, html_title, note=note)
    elif fmt == "html_month":
        # Calendario mensual: incluye TODO el mes de la fecha "desde" (o del mes actual).
        ref = start_date if start else (end_date if end else now().date())
        y, m = ref.year, ref.month
        first = date(y, m, 1)
        last = date(y + (m // 12), (m % 12) + 1, 1) - timedelta(days=1)
        month_events = session.exec(
            eventos_vigentes().where(CalendarEvent.event_date >= first,
                                        CalendarEvent.event_date <= last)
            .order_by(CalendarEvent.event_date)).all()
        html = calendar_export.render_html_month(month_events, y, m, note=note)
    elif fmt == "html_visual":
        html = calendar_export.render_html_visual(events, html_title, note=note)
    else:  # "html" -> HTML texto (simple)
        html = calendar_export.render_html(events, html_title, note=note)

    # Blindaje: el mismo mailing (mismo usuario, asunto, formato, fechas,
    # destinatarios y anexos) no se repite antes de 60 s, aunque se pulse otra vez.
    import hashlib
    import time as _time
    huella = hashlib.sha256(repr((user.id, subject, fmt, start, end, sorted(recipients),
                                  [(n, len(r)) for n, r, _ in attachments])).encode()).hexdigest()
    MAILING_REPETIR_S = appsettings.get_int("mailing_repetir_segundos")   # Configuración → Límites de uso
    hace = _time.time() - _MAILINGS_RECIENTES.get(huella, 0)
    if hace < MAILING_REPETIR_S:
        logs.warn("correo.mailing", "MAIL-016", f"Usuario {user.id}: mailing repetido a los {hace:.0f} s, no se envía de nuevo")
        return RedirectResponse("/admin/calendario?err=" + quote(
            f"Este mailing ya se envió hace {hace:.0f} s a los mismos destinatarios. "
            f"Si de verdad quieres repetirlo, espera {MAILING_REPETIR_S} segundos."), status_code=303)
    _MAILINGS_RECIENTES[huella] = _time.time()
    for k in [k for k, t in _MAILINGS_RECIENTES.items() if _time.time() - t > MAILING_REPETIR_S]:
        _MAILINGS_RECIENTES.pop(k, None)              # no acumular huellas viejas

    send_email(session, subject, recipients, html, attachments=attachments or None)

    # Notificación in-app solo cuando el envío es de un único día
    if single_day:
        body = "; ".join(e.title for e in events) if events else "Sin eventos."
        from ..services.notifications import notify
        for u in targets:
            notify(session, u.id, f"Puntos de Control de día ({single_day.strftime('%d-%m')})",
                   body, link="/calendario")

    return RedirectResponse(
        f"/admin/calendario?ok=Enviado a {len(recipients)} destinatario(s)", status_code=303)


@router.get("/calendario/preview")
def cal_mailing_preview(start: str = "", end: str = "", fmt: str = "html_visual",
                        note: str = "", user: User = Depends(permiso("admin_calendario", "ver")),
                        session: Session = Depends(get_session)):
    """Vista previa del correo del calendario: se abre en una pestaña nueva y
    muestra exactamente cómo se verá el correo según el formato elegido."""
    from ..services import calendar_export

    # Calendario mensual: muestra TODO el mes de la fecha "desde" (o del mes actual).
    if fmt == "html_month":
        try:
            ref = date.fromisoformat(start.strip()) if start.strip() else now().date()
        except Exception:
            ref = now().date()
        y, m = ref.year, ref.month
        first = date(y, m, 1)
        last = date(y + (m // 12), (m % 12) + 1, 1) - timedelta(days=1)
        month_events = session.exec(
            eventos_vigentes().where(CalendarEvent.event_date >= first,
                                        CalendarEvent.event_date <= last)
            .order_by(CalendarEvent.event_date)).all()
        return HTMLResponse(calendar_export.render_html_month(month_events, y, m, note=note))

    query = eventos_vigentes().order_by(CalendarEvent.event_date)
    try:
        if start.strip():
            query = query.where(CalendarEvent.event_date >= date.fromisoformat(start.strip()))
        if end.strip():
            query = query.where(CalendarEvent.event_date <= date.fromisoformat(end.strip()))
    except Exception:
        pass
    events = session.exec(query).all()
    if start and end:
        title = f"Calendario XM ISA — {start} a {end}"
    elif start:
        title = f"Calendario XM ISA — desde {start}"
    elif end:
        title = f"Calendario XM ISA — hasta {end}"
    else:
        title = "Calendario XM ISA"

    if fmt == "pdf":
        pdf = calendar_export.render_pdf(events, title, note=note)
        if pdf:
            return Response(pdf, media_type="application/pdf")
        return HTMLResponse(calendar_export.render_html_visual(events, title, note=note))
    if fmt == "html":
        return HTMLResponse(calendar_export.render_html(events, title, note=note))
    return HTMLResponse(calendar_export.render_html_visual(events, title, note=note))


@router.post("/calendario/ia")
def cal_ia(request: Request, prompt: str = Form(""), parsed_json: str = Form(""),
           user: User = Depends(permiso("admin_calendario", "crear")), session: Session = Depends(get_session)):
    """Carga eventos al calendario a partir de lenguaje natural (IA).

    Paso 1 (prompt): interpreta el texto y muestra una vista previa.
    Paso 2 (parsed_json): confirma la vista previa y crea los eventos."""
    from ..services import ai as ai_service

    if parsed_json:
        try:
            pending = json.loads(parsed_json)
        except Exception:
            return RedirectResponse("/admin/calendario?err=No se pudo leer la vista previa",
                                    status_code=303)
        created = 0
        valid_cats = {c.value for c in EventCategory}
        for e in pending:
            if not isinstance(e, dict):
                continue
            try:
                d = date.fromisoformat(str(e.get("event_date", "")).strip())
            except Exception:
                continue
            title = str(e.get("title", "")).strip()
            if not title:
                continue
            cat = str(e.get("category", "recordatorio")).strip().lower()
            if cat not in valid_cats:
                cat = "recordatorio"
            session.add(CalendarEvent(
                event_date=d,
                event_time=_parse_time(str(e.get("event_time", "")).strip()),
                category=EventCategory(cat),
                title=title,
                description=str(e.get("description", "")).strip(),
                created_by=user.id,
            ))
            created += 1
        try:
            session.commit()
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            return RedirectResponse(
                f"/admin/calendario?err=No se pudieron guardar los eventos: {quote(str(exc))}",
                status_code=303)
        return RedirectResponse(
            f"/admin/calendario?ok=Se cargaron {created} evento(s) al calendario",
            status_code=303)

    prompt = prompt.strip()
    if not prompt:
        return RedirectResponse("/admin/calendario?err=Escribe el prompt del calendario",
                                status_code=303)
    # Mismos blindajes que el chat: sin acceso a IA o con el tope del mes
    # alcanzado no se llama al proveedor (no se gastan tokens).
    if not user.ai_access:
        return RedirectResponse("/admin/calendario?err=" + quote(
            "Tu acceso a la IA está desactivado: carga los hitos manualmente o pide que lo habiliten"), status_code=303)
    if ai_service.over_monthly_limit(session, user.id):
        aviso = ai_service.aviso_tope(session, user, "carga de eventos")
        return RedirectResponse("/admin/calendario?err=" + quote(aviso + " Mientras tanto, carga los hitos manualmente."),
                                status_code=303)
    events, err = ai_service.parse_calendar_events(session, user.id, prompt)
    if err:
        return RedirectResponse(f"/admin/calendario?err={quote(err)}", status_code=303)
    if not events:
        return RedirectResponse("/admin/calendario?err=No se identificaron eventos en el texto",
                                status_code=303)
    return render(request, "admin/calendar_admin.html", **_contexto_calendario(session, user),
                  parsed_events=events, parsed_json=json.dumps(events, ensure_ascii=False))


# --------------------------------------------------------------------------- #
# Base de conocimiento
# --------------------------------------------------------------------------- #
@router.get("/kb")
def kb_admin(request: Request, eliminados: int = 0, user: User = Depends(permiso("admin_kb", "ver")),
             session: Session = Depends(get_session)):
    docs = session.exec(documentos_vigentes().order_by(KBDocument.updated_at.desc(), KBDocument.id.desc())).all()
    counts = {}
    with_emb = {}       # fragmentos CON embedding (clave para la búsqueda semántica)
    con_original = set(session.exec(select(KBArchivo.arc_documento)).all())
    actual = ai.modelo_embeddings_actual()
    estado = {}         # qué tan lista está la búsqueda de cada documento y qué hacer
    for d in docs:
        chunks = session.exec(select(KBChunk).where(KBChunk.document_id == d.id)).all()
        counts[d.id] = len(chunks)
        con = [c for c in chunks if (c.embedding or "").strip()]
        with_emb[d.id] = len(con)
        modelos = {c.embedding_model for c in con}
        if not chunks:
            estado[d.id] = ("subir", "Sin texto", "No se pudo leer texto del archivo: vuelve a subirlo.")
        elif not actual:
            estado[d.id] = ("sin_ia", "Por palabras", "No hay proveedor de IA configurado: el asistente lo busca por palabras exactas.")
        elif not con:
            estado[d.id] = ("reindexar", "Sin huella", "La IA no respondió al indexarlo: solo se encuentra por palabras. Reindexa.")
        elif len(con) < len(chunks):
            estado[d.id] = ("reindexar", "Incompleta", f"{len(con)} de {len(chunks)} fragmentos con huella. Reindexa.")
        elif None in modelos:
            estado[d.id] = ("reindexar", "Modelo desconocido",
                            "Se indexó antes de registrar el modelo: reindexa para asegurar que sirve con el proveedor actual.")
        elif modelos != {actual}:
            estado[d.id] = ("reindexar", "Otro modelo",
                            f"Se indexó con {', '.join(sorted(m for m in modelos if m))} y hoy se usa {actual}: "
                            "el asistente no lo encuentra por significado. Reindexa.")
        else:
            estado[d.id] = ("ok", "Al día", f"Indexado con {actual}: el asistente lo encuentra por significado.")
    por_reindexar = sum(1 for e in estado.values() if e[0] == "reindexar")
    # Listado de administración: lo más reciente primero (el asistente usa su propio orden).
    suggestions = session.exec(select(ChatSuggestion).order_by(ChatSuggestion.id.desc())).all()
    es_super = permisos.es_superadmin(user.rol_id)     # ver y restaurar eliminados: solo el rol 1
    borrados = session.exec(select(KBDocument).where(KBDocument.deleted_at != None)  # noqa: E711
                            .order_by(KBDocument.deleted_at.desc())).all() if es_super else []
    return render(request, "admin/kb_admin.html", user=user, docs=docs, counts=counts,
                  with_emb=with_emb, suggestions=suggestions, con_original=con_original,
                  estado=estado, por_reindexar=por_reindexar, modelo_actual=actual,
                  kb_tipos=",".join(tipos("kb_archivo_tipos")), kb_tipos_etiqueta=etiqueta(tipos("kb_archivo_tipos")),
                  kb_max_mb=appsettings.get_int("kb_archivo_max_mb"),
                  sin_original=sum(1 for d in docs if d.id not in con_original),
                  ai_enabled=bool(actual),
                  eliminados=bool(eliminados and es_super), borrados=borrados,
                  system_prompt=appsettings.get("chat_system_prompt"))


@router.post("/kb/subir")
async def kb_upload(request: Request, title: str = Form(""), file: UploadFile = File(...),
                    user: User = Depends(permiso("admin_kb", "crear")), session: Session = Depends(get_session)):
    # Restringir el tipo de archivo: solo documentos de texto que la IA pueda leer.
    if not is_allowed(file.filename, "kb_archivo_tipos"):
        return RedirectResponse(
            f"/admin/kb?err={quote('Tipo de archivo no permitido. Solo: ' + etiqueta(tipos('kb_archivo_tipos')) + '.')}",
            status_code=303)
    KB_MAX_BYTES = max_bytes("kb_archivo_max_mb")
    raw = await file.read(KB_MAX_BYTES + 1)
    if len(raw) > KB_MAX_BYTES:
        return RedirectResponse(f"/admin/kb?err={quote(f'El archivo supera {KB_MAX_BYTES // (1024 * 1024)} MB.')}",
                                status_code=303)
    text = extract_text(file.filename, raw)
    # Si no se pudo extraer texto, no crear un documento vacío (no sería consultable).
    if not (text or "").strip():
        return RedirectResponse(
            f"/admin/kb?err={quote('No se pudo extraer texto del documento (¿escaneado como imagen o PDF sin texto?). Súbelo en PDF con texto seleccionable.')}",
            status_code=303)
    doc = KBDocument(title=title or file.filename, source_filename=file.filename,
                     updated_by=user.id)
    session.add(doc)
    session.commit()
    session.refresh(doc)
    # Se guarda el ORIGINAL: permite reindexar desde el archivo real y descargarlo.
    session.add(KBArchivo(arc_documento=doc.id, arc_nombre=file.filename[:255], arc_tamano=len(raw),
                          arc_tipo=(file.content_type or "application/octet-stream")[:120], arc_contenido=raw))
    session.commit()
    n = ai.index_document(session, doc, text, user_id=user.id)
    return RedirectResponse(
        f"/admin/kb?ok={quote(f'Documento indexado en {n} fragmento(s); original guardado')}", status_code=303)


@router.post("/kb/{did}/borrar")
def kb_delete(did: int, user: User = Depends(permiso("admin_kb", "eliminar")),
              session: Session = Depends(get_session)):
    """Borrado LÓGICO: el documento deja de usarse en el asistente; sus fragmentos
    se conservan y el Superadministrador puede restaurarlo."""
    doc = session.get(KBDocument, did)
    if doc is not None and doc.deleted_at is None:
        doc.deleted_at = now()
        session.add(doc)
        session.commit()
        logs.info("kb", "KB-002", f"Usuario {user.id} eliminó el documento {doc.id}")
    return RedirectResponse("/admin/kb?ok=" + quote("Documento eliminado: el asistente ya no lo usa"), status_code=303)


@router.post("/kb/restaurar")
def kb_restore(ids: list[int] = Form(default=[]), user: User = Depends(require_superadmin),
               session: Session = Depends(get_session)):
    """Restaura en lote los documentos marcados (solo Superadministrador)."""
    n = 0
    for did in set(ids):
        doc = session.get(KBDocument, did)
        if doc is not None and doc.deleted_at is not None:
            doc.deleted_at = None
            doc.updated_at = now()          # vuelve a la base: reinicia las conversaciones
            session.add(doc)
            n += 1
    session.commit()
    if not n:
        return RedirectResponse("/admin/kb?eliminados=1&err=" + quote("Marca al menos un documento para restaurar"),
                                status_code=303)
    logs.info("kb", "KB-003", f"Usuario {user.id} restauró {n} documento(s)")
    return RedirectResponse("/admin/kb?ok=" + quote(f"{n} documento(s) restaurado(s): el asistente vuelve a usarlos"),
                            status_code=303)




def _texto_para_reindexar(session: Session, doc) -> tuple:
    """(texto, desde_original). Con archivo original se vuelve a leer el archivo
    real (hipervínculos incluidos); si no hay original, se rearma el texto desde
    los fragmentos guardados (documentos cargados antes del 25/11/2026)."""
    arc = session.exec(select(KBArchivo).where(KBArchivo.arc_documento == doc.id)).first()
    if arc is not None:
        texto = extract_text(arc.arc_nombre, arc.arc_contenido)
        if (texto or "").strip():
            return texto, True
    chunks = session.exec(select(KBChunk).where(KBChunk.document_id == doc.id).order_by(KBChunk.ordinal)).all()
    return "\n\n".join(c.content or "" for c in chunks), False


@router.post("/kb/{did}/reindexar")
def kb_reindex(did: int, user: User = Depends(permiso("admin_kb", "editar")),
               session: Session = Depends(get_session)):
    """Vuelve a calcular fragmentos y huellas de UN documento, desde su archivo
    original si está guardado."""
    doc = session.get(KBDocument, did)
    if not doc or doc.deleted_at is not None:
        return RedirectResponse("/admin/kb?err=Documento no encontrado", status_code=303)
    texto, original = _texto_para_reindexar(session, doc)
    if not texto.strip():
        return RedirectResponse(
            f"/admin/kb?err={quote(f'El documento “{doc.title}” no tiene texto. Vuelve a subirlo.')}", status_code=303)
    n = ai.index_document(session, doc, texto, user_id=user.id)
    nota = "desde el archivo original" if original else "sin archivo original: para recuperar enlaces vuelve a subirlo"
    return RedirectResponse(f"/admin/kb?ok={quote(f'“{doc.title}” reindexado ({n} fragmentos, {nota})')}",
                            status_code=303)


@router.post("/kb/reindexar-todo")
def kb_reindex_all(user: User = Depends(permiso("admin_kb", "editar")),
                   session: Session = Depends(get_session)):
    """Reindexa TODOS los documentos vigentes (desde el original cuando existe)."""
    docs = session.exec(documentos_vigentes()).all()
    ok = fail = sin_original = 0
    for doc in docs:
        texto, original = _texto_para_reindexar(session, doc)
        if not texto.strip():
            fail += 1
            continue
        try:
            ai.index_document(session, doc, texto, user_id=user.id)
            ok += 1
            sin_original += 0 if original else 1
        except Exception:
            fail += 1
    msg = f"Reindexados {ok} documento(s)"
    if sin_original:
        msg += f" ({sin_original} sin archivo original: vuelve a subirlos para recuperar sus enlaces)"
    if fail:
        msg += f", {fail} sin texto o con error"
    return RedirectResponse(f"/admin/kb?ok={quote(msg)}", status_code=303)


@router.get("/kb/{did}/original")
def kb_download(did: int, user: User = Depends(permiso("admin_kb", "ver")),
                session: Session = Depends(get_session)):
    """Descarga el archivo original del documento."""
    arc = session.exec(select(KBArchivo).where(KBArchivo.arc_documento == did)).first()
    if arc is None:
        raise HTTPException(status_code=404, detail="Este documento no tiene archivo original guardado")
    nombre = arc.arc_nombre.replace('"', "")
    return Response(arc.arc_contenido, media_type=arc.arc_tipo or "application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"; filename*=UTF-8\'\'{quote(nombre)}'})


@router.post("/kb/prompt")
def kb_prompt(system_prompt: str = Form(...), user: User = Depends(permiso("admin_kb", "editar")),
              session: Session = Depends(get_session)):
    if not system_prompt.strip():
        return RedirectResponse(f"/admin/kb?err={quote('El prompt no puede quedar vacío')}",
                                status_code=303)
    _set_setting(session, "chat_system_prompt", system_prompt, user.id)
    session.commit()
    appsettings.load(session)
    return RedirectResponse("/admin/kb", status_code=303)


@router.post("/kb/sugerencia")
def kb_suggestion_add(text: str = Form(...), user: User = Depends(permiso("admin_kb", "crear")),
                      session: Session = Depends(get_session)):
    n = len(session.exec(select(ChatSuggestion)).all())
    session.add(ChatSuggestion(text=text, order=n))
    session.commit()
    return RedirectResponse("/admin/kb", status_code=303)


@router.post("/kb/sugerencia/{sid}/borrar")
def kb_suggestion_del(sid: int, user: User = Depends(permiso("admin_kb", "eliminar")),
                      session: Session = Depends(get_session)):
    s = session.get(ChatSuggestion, sid)
    if s:
        session.delete(s)
        session.commit()
    return RedirectResponse("/admin/kb", status_code=303)


# --------------------------------------------------------------------------- #
# Proveedor de IA + consumo
# --------------------------------------------------------------------------- #
@router.get("/ia")
def ai_dashboard(request: Request, fu: str = "", fd: str = "", fh: str = "", fs: str = "",
                 user: User = Depends(permiso("admin_ia", "ver")), session: Session = Depends(get_session)):
    """Control → Consumo de IA: tablero (KPIs, tendencia, top de usuarios,
    secciones y modelos) + detalle filtrable. Los cálculos viven en
    services/ai_metrics.py; la configuración, en Administración → Configuración."""
    from ..services import ai_metrics
    usuarios = session.exec(select(User).order_by(User.full_name)).all()
    return render(request, "admin/ai_dashboard.html", user=user,
                  data=ai_metrics.resumen(session),
                  det=ai_metrics.detalle(session, fu, fd, fh, fs),
                  filters={"fu": fu, "fd": fd, "fh": fh, "fs": fs}, all_users=usuarios,
                  feature_label=ai_metrics.FEATURE_LABEL)


def auditoria_historial(session: Session) -> list:
    from .. import auditoria
    return auditoria.historial(session, limite=100)


def _set_setting(session: Session, key: str, value: str, uid: int) -> None:
    """Guarda una clave del catálogo validando su valor antes (un valor inválido
    nunca llega a la base; responde 400 con el motivo)."""
    check, expected = appsettings.CATALOG[key]
    if not check(value):
        raise HTTPException(status_code=400, detail=f"Valor inválido para {key}: se espera {expected}")
    row = session.get(Setting, key)
    if not row:
        row = Setting(key=key)
    from .. import auditoria
    auditoria.registrar(session, key, row.value, value, uid, "pantalla")   # historial (secretos ocultos)
    row.value = value
    row.updated_by = uid
    row.updated_at = now()
    session.add(row)


def _numero(texto: str, decimal: bool = False) -> str:
    """Valor numérico escrito con formato colombiano -> texto que guarda la base.
    '200.000' -> '200000'; '$4.000' -> '4000'; '0,3' -> '0.3'; '0.3' (decimal) -> '0.3'."""
    t = (texto or "").replace("US$", "").replace("$", "").replace("COP", "").replace("tokens", "")
    t = "".join(t.split())
    if not t:
        return ""
    if "," in t:                                   # coma = decimal; puntos = miles
        t = t.replace(".", "").replace(",", ".")
    elif decimal and t.count(".") == 1:           # 0.3 en un campo decimal: punto decimal
        pass
    else:                                          # 4.000 / 200.000: puntos = miles
        t = t.replace(".", "")
    if not decimal and "." in t:                   # campo entero: sin decimales
        t = t.split(".")[0] or "0"
    return t


def _alerta_incoherente(precio: str, tasa: str, tope: str, alerta: str) -> str:
    """La alerta de gasto (COP por usuario al mes) debe ser MENOR que lo que
    cuesta el tope: si no, nunca avisa o avisa cuando ya está bloqueado.
    Devuelve el mensaje de error o "" si es coherente."""
    try:
        p, t, tp, a = float(precio or 0), float(tasa or 0), int(float(tope or 0)), float(alerta or 0)
    except ValueError:
        return ""                                  # el formato lo valida el catálogo
    if a <= 0 or tp <= 0:
        return ""                                  # sin alerta o sin tope: no hay conflicto
    costo = tp / 1_000_000 * p * t
    if costo <= 0:
        return "Con precio 0 no hay gasto en pesos: deja la alerta de gasto en 0"
    if a >= costo:
        return (f"La alerta de gasto ({cop_fmt(a)}) debe ser menor que lo que cuesta el tope "
                f"({cop_fmt(costo)}) para avisar a tiempo")
    return ""


@router.post("/configuracion/ia")
def settings_ai_save(api_key: str = Form(""), base_url: str = Form(""), model: str = Form(""),
                     embedding_model: str = Form(""), price_per_1m_usd: str = Form(""),
                     usd_to_cop: str = Form(""), monthly_cost_alert_cop: str = Form(""),
                     ai_monthly_token_limit: str = Form(""),
                     user: User = Depends(permiso("admin_ia_config", "editar")),
                     session: Session = Depends(get_session)):
    """Configuración → Inteligencia artificial: permiso Configuración · IA (editar)."""
    # Cambiar de proveedor con la llave anterior la dejaría apuntando a otro
    # servicio: si cambia el proveedor, se exige escribir la llave nueva.
    if not ai.proveedor_valido(base_url):
        return RedirectResponse("/admin/configuracion?err=" + quote(
            "Proveedor de IA no soportado: elige OpenAI o Gemini") + "#ia", status_code=303)
    antes = ai.provider_name({"base_url": appsettings.get("ai_base_url")})
    despues = ai.provider_name({"base_url": base_url.strip()})
    if antes != despues and not api_key.strip() and appsettings.get("ai_api_key"):
        return RedirectResponse("/admin/configuracion?err=" + quote(
            f"Cambiaste el proveedor de {antes} a {despues}: escribe la llave del nuevo proveedor") + "#ia",
            status_code=303)
    if api_key.strip():                     # la llave solo se reemplaza si se escribe una nueva
        _set_setting(session, "ai_api_key", api_key.strip(), user.id)
    _set_setting(session, "ai_base_url", base_url.strip(), user.id)
    if model.strip():
        _set_setting(session, "ai_model", model.strip(), user.id)
    if embedding_model.strip():
        _set_setting(session, "ai_embedding_model", embedding_model.strip(), user.id)
    precio, tasa = _numero(price_per_1m_usd, decimal=True), _numero(usd_to_cop)
    alerta, tope = _numero(monthly_cost_alert_cop) or "0", _numero(ai_monthly_token_limit)
    error = _alerta_incoherente(precio or appsettings.get("ai_price_per_1m_usd"),
                                tasa or appsettings.get("ai_usd_to_cop"),
                                tope or appsettings.get("ai_monthly_token_limit"), alerta)
    if error:
        return RedirectResponse("/admin/configuracion?err=" + quote(error) + "#ia", status_code=303)
    for clave, valor in (("ai_price_per_1m_usd", precio), ("ai_usd_to_cop", tasa),
                         ("ai_monthly_cost_alert_cop", alerta), ("ai_monthly_token_limit", tope)):
        if not valor:
            continue
        check, _ = appsettings.CATALOG[clave]
        if not check(valor):                        # mensaje claro en vez de un 400
            session.rollback()
            return RedirectResponse("/admin/configuracion?err=" + quote(
                "Revisa los costos y límites de IA: escribe solo números (ej. 200.000 o 0,3)") + "#ia", status_code=303)
        _set_setting(session, clave, valor, user.id)
    session.commit()
    appsettings.load(session)
    ai.reset_client()
    return RedirectResponse("/admin/configuracion?ok=" + quote("Inteligencia artificial actualizada") + "#ia",
                            status_code=303)


@router.post("/configuracion/ia/quitar-llave")
def settings_ai_clear_key(user: User = Depends(permiso("admin_ia_config", "editar")), session: Session = Depends(get_session)):
    """Deja la llave VACÍA (no borra la fila: la clave es obligatoria en el
    catálogo y borrarla dejaba la configuración inválida)."""
    _set_setting(session, "ai_api_key", "", user.id)
    session.commit()
    appsettings.load(session)
    ai.reset_client()
    return RedirectResponse("/admin/configuracion?ok=" + quote("Llave de IA quitada: el asistente queda sin proveedor") + "#ia",
                            status_code=303)


def _parse_time(raw: str) -> Optional[time]:
    """Interpreta una hora en distintos formatos y devuelve un time naive.

    Soportado: HH:MM, H:MM, HH:MM:SS, 12h con am/pm (español/inglés),
    "14h30", "14 hrs", "a las 14:00", etc. Devuelve None si está vacía o es
    inválida. Es más tolerante que strptime porque la IA no siempre normaliza."""
    raw = (raw or "").strip()
    if not raw:
        return None

    low = raw.lower()
    # Detección de AM/PM (español/inglés): p.m./pm, a.m./am
    pm = None
    if re.search(r"p\.?\s?m", low):
        pm = True
    elif re.search(r"a\.?\s?m", low):
        pm = False

    # HH:MM(:SS), tolerando "a las 14:00", "14:00 hrs", "14h30", etc.
    m = re.search(r"(\d{1,2})\s*[:h]\s*(\d{2})(?:\s*[:.]\s*(\d{2}))?", low)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
    else:
        m = re.search(r"(\d{1,2})", low)
        if not m:
            return None
        hour, minute = int(m.group(1)), 0

    if pm is True and hour < 12:
        hour += 12
    elif pm is False and hour == 12:
        hour = 0

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return time(hour, minute)


# --------------------------------------------------------------------------- #
# Configuración general (app + SMTP) — almacenada en la tabla `settings`
# --------------------------------------------------------------------------- #
@router.get("/configuracion")
def settings_admin(request: Request, user: User = Depends(permiso_alguno(("admin_config", "ver"), ("admin_correo", "ver"),
                                                                         ("admin_correo_diario", "ver"),
                                                                         ("admin_adjuntos", "ver"), ("admin_limites", "ver"),
                                                                         ("admin_ia_config", "ver"))),
                   session: Session = Depends(get_session)):
    cfg = appsettings.load(session)
    from ..services.smtp_providers import DOMAIN_MAP, PROVIDERS, provider_choices
    from ..services import ai_metrics
    ia = {**ai_metrics.proveedor(), "base_url": appsettings.get("ai_base_url"),
          "precio": ai.pricing(), "alerta_cop": appsettings.get_float("ai_monthly_cost_alert_cop"),
          "tope_general": appsettings.get_int("ai_monthly_token_limit")}
    return render(request, "admin/settings_admin.html", user=user, cfg=cfg,
                  smtp_providers=provider_choices(), ia=ia,
                  historial=auditoria_historial(session),
                  smtp_presets={"providers": {k: {"label": v[0], "host": v[1], "port": v[2], "security": v[3]}
                                              for k, v in PROVIDERS.items()}, "domains": DOMAIN_MAP},
                  # Cada card según su permiso en Roles y permisos (ver = la ve; editar = la cambia).
                  p_app_ver=permisos.tiene(user, "admin_config", "ver"),
                  p_app_edit=permisos.tiene(user, "admin_config", "editar"),
                  p_correo_ver=permisos.tiene(user, "admin_correo", "ver"),
                  p_correo_edit=permisos.tiene(user, "admin_correo", "editar"),
                  p_cd_ver=permisos.tiene(user, "admin_correo_diario", "ver"),
                  p_cd_edit=permisos.tiene(user, "admin_correo_diario", "editar"),
                  active_users=session.exec(select(User).where(User.is_active == True)  # noqa: E712
                                            .order_by(User.created_at.desc(), User.id.desc())).all(),
                  daily_ids=set(appsettings.get_ids("mailing_daily_recipients")),
                  p_adj_ver=permisos.tiene(user, "admin_adjuntos", "ver"),
                  p_adj_edit=permisos.tiene(user, "admin_adjuntos", "editar"),
                  p_lim_ver=permisos.tiene(user, "admin_limites", "ver"),
                  p_lim_edit=permisos.tiene(user, "admin_limites", "editar"),
                  p_ia_ver=permisos.tiene(user, "admin_ia_config", "ver"),
                  p_ia_edit=permisos.tiene(user, "admin_ia_config", "editar"))


@router.post("/configuracion")
def settings_save(app_name: str = Form(""), base_url: str = Form(""),
                  app_env: str = Form("development"),
                  login_intentos_max: str = Form(""), login_bloqueo_minutos: str = Form(""),
                  sesion_inactividad_minutos: str = Form(""),
                  sesion_cerrar_con_navegador: list[str] = Form(default=[]),
                  user: User = Depends(permiso("admin_config", "editar")),
                  session: Session = Depends(get_session)):
    """Card Aplicación (cada card guarda lo suyo: Correo e IA tienen su ruta).
    El tope de tokens vive en la card de IA; el asunto del correo diario, en
    Calendario y mailing."""
    bloqueo = {}
    for clave, etiqueta, v in (("login_intentos_max", "intentos fallidos permitidos", login_intentos_max),
                               ("login_bloqueo_minutos", "minutos de bloqueo", login_bloqueo_minutos),
                               ("sesion_inactividad_minutos", "minutos de inactividad", sesion_inactividad_minutos)):
        v = _numero(v)
        if not v:                               # vacío = conserva el valor actual
            continue
        check, esperado = appsettings.CATALOG[clave]
        if not check(v):
            return RedirectResponse("/admin/configuracion?err=" + quote(
                f"Aplicación: valor inválido en {etiqueta} (se espera {esperado})") + "#aplicacion", status_code=303)
        bloqueo[clave] = v
    if app_name.strip():
        _set_setting(session, "app_name", app_name.strip(), user.id)
    _set_setting(session, "base_url", base_url.strip(), user.id)
    _set_setting(session, "app_env", app_env.strip(), user.id)
    for clave, v in bloqueo.items():
        _set_setting(session, clave, v, user.id)
    if sesion_cerrar_con_navegador:             # casilla: "false" oculto + "true" si está marcada
        _set_setting(session, "sesion_cerrar_con_navegador",
                     "true" if "true" in sesion_cerrar_con_navegador else "false", user.id)
    session.commit()
    appsettings.load(session)
    from ..templating import templates
    templates.env.globals["app_name"] = appsettings.get("app_name")
    return RedirectResponse("/admin/configuracion?ok=" + quote("Aplicación actualizada") + "#aplicacion",
                            status_code=303)


_ADJUNTOS = ("asistente_adjunto_tipos", "asistente_adjunto_max_mb", "mailing_adjuntos_tipos",
             "mailing_adjuntos_max_archivos", "mailing_adjuntos_max_mb", "mailing_adjuntos_total_mb",
             "kb_archivo_tipos", "kb_archivo_max_mb")


@router.post("/configuracion/adjuntos")
async def settings_attachments_save(request: Request, user: User = Depends(permiso("admin_adjuntos", "editar")),
                                    session: Session = Depends(get_session)):
    """Card Archivos adjuntos: tipos y límites del asistente, el mailing y la base
    de conocimiento (antes fijos en el código)."""
    form = await request.form()
    nuevos = {}
    for clave in _ADJUNTOS:
        v = str(form.get(clave, "")).strip()
        if clave.endswith("_tipos"):
            v = ",".join(x.strip().lower() if x.strip().startswith(".") else "." + x.strip().lower()
                         for x in v.split(",") if x.strip())
        else:
            v = _numero(v)
        check, esperado = appsettings.CATALOG[clave]
        if not check(v):
            return RedirectResponse("/admin/configuracion?err=" + quote(
                f"Archivos adjuntos: valor inválido en {clave.replace('_', ' ')} (se espera {esperado})") + "#adjuntos",
                status_code=303)
        nuevos[clave] = v
    if int(nuevos["mailing_adjuntos_total_mb"]) < int(nuevos["mailing_adjuntos_max_mb"]):
        return RedirectResponse("/admin/configuracion?err=" + quote(
            "Archivos adjuntos: el peso total del mailing no puede ser menor que el peso por archivo") + "#adjuntos",
            status_code=303)
    for clave, v in nuevos.items():
        _set_setting(session, clave, v, user.id)
    session.commit()
    appsettings.load(session)
    return RedirectResponse("/admin/configuracion?ok=" + quote("Archivos adjuntos actualizados") + "#adjuntos",
                            status_code=303)


_LIMITES = ("asistente_max_caracteres", "riesgo_min_palabras", "riesgo_max_caracteres",
            "usuarios_import_max_kb", "usuarios_import_max_filas", "mailing_repetir_segundos")


@router.post("/configuracion/limites")
async def settings_limits_save(request: Request, user: User = Depends(permiso("admin_limites", "editar")),
                               session: Session = Depends(get_session)):
    """Card Límites de uso: largo de mensajes y riesgos, importación de usuarios y
    tiempo para repetir un mailing (antes fijos en el código)."""
    form = await request.form()
    nuevos = {}
    for clave in _LIMITES:
        v = _numero(str(form.get(clave, "")))
        check, esperado = appsettings.CATALOG[clave]
        if not check(v):
            return RedirectResponse("/admin/configuracion?err=" + quote(
                f"Límites de uso: valor inválido en {clave.replace('_', ' ')} (se espera {esperado})") + "#limites",
                status_code=303)
        nuevos[clave] = v
    if int(nuevos["riesgo_max_caracteres"]) > int(nuevos["asistente_max_caracteres"]):
        return RedirectResponse("/admin/configuracion?err=" + quote(
            "Límites de uso: el largo de un riesgo no puede ser mayor que el de un mensaje") + "#limites", status_code=303)
    for clave, v in nuevos.items():
        _set_setting(session, clave, v, user.id)
    session.commit()
    appsettings.load(session)
    return RedirectResponse("/admin/configuracion?ok=" + quote("Límites de uso actualizados") + "#limites",
                            status_code=303)


_CORREO_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@router.post("/configuracion/correo")
def settings_mail_save(smtp_provider: str = Form("custom"),
                       smtp_host: str = Form(""), smtp_port: str = Form(""),
                       smtp_security: str = Form("starttls"),
                       smtp_user: str = Form(""), smtp_password: str = Form(""),
                       smtp_from: str = Form(""), smtp_from_name: str = Form(""),
                       smtp_reply_to: str = Form(""),
                       user: User = Depends(permiso("admin_correo", "editar")),
                       session: Session = Depends(get_session)):
    """Card Correo (SMTP): todos los datos de la conexión quedan en la base. La
    plantilla (Gmail, Outlook…) solo rellena servidor/puerto/seguridad en pantalla."""
    def error(msg: str):
        session.rollback()
        return RedirectResponse("/admin/configuracion?err=" + quote(msg) + "#correo", status_code=303)

    host, cuenta = smtp_host.strip().lower(), smtp_user.strip()
    seguridad = (smtp_security or "starttls").strip().lower()
    puerto = _numero(smtp_port) or ("465" if seguridad == "ssl" else "587")
    remitente, responder = smtp_from.strip(), smtp_reply_to.strip()
    if cuenta and not host:
        return error("Escribe el servidor SMTP (o elige una plantilla que lo complete).")
    if not puerto.isdigit() or not 1 <= int(puerto) <= 65535:
        return error("El puerto debe ser un número entre 1 y 65535 (normalmente 587 o 465).")
    if seguridad not in ("starttls", "ssl", "plain"):
        return error("Elige la seguridad de la conexión: STARTTLS, SSL/TLS o sin cifrado.")
    for etiqueta_campo, valor in (("usuario", cuenta), ("correo remitente", remitente), ("responder a", responder)):
        if valor and not _CORREO_RE.match(valor):
            return error(f"El {etiqueta_campo} no es un correo válido: {valor}")
    # Cuenta y remitente pertenecen al proveedor: si cambia el proveedor (o el
    # servidor), la cuenta, la contraseña y el remitente anteriores no sirven.
    cuenta_antes = appsettings.get("smtp_user").strip()
    otro_proveedor = ((smtp_provider or "custom").strip() != (appsettings.get("smtp_provider").strip() or "custom")
                      or host != appsettings.get("smtp_host").strip().lower())
    if otro_proveedor and cuenta_antes:
        if not cuenta or cuenta.lower() == cuenta_antes.lower():
            return error("Cambiaste de proveedor: escribe la cuenta (usuario) del nuevo proveedor.")
        if remitente and remitente.lower() == appsettings.get("smtp_from").strip().lower():
            return error("Cambiaste de proveedor: el correo remitente debe ser de la nueva cuenta (o déjalo vacío).")
        if not smtp_password.strip():
            return error("Cambiaste de proveedor: escribe la contraseña de la nueva cuenta.")
    # Otra cuenta u otro servidor con la contraseña anterior no funcionaría: se exige la nueva.
    cambia = (host != appsettings.get("smtp_host").strip().lower() or cuenta != cuenta_antes)
    if cambia and appsettings.get("smtp_password") and not smtp_password.strip():
        return error("Cambiaste el servidor o el usuario: escribe también la contraseña de esa cuenta.")
    for clave, valor in (("smtp_provider", (smtp_provider or "custom").strip()), ("smtp_host", host),
                         ("smtp_port", puerto), ("smtp_security", seguridad), ("smtp_user", cuenta),
                         ("smtp_from", remitente), ("smtp_from_name", smtp_from_name.strip()[:120]),
                         ("smtp_reply_to", responder)):
        _set_setting(session, clave, valor, user.id)
    if smtp_password.strip():
        _set_setting(session, "smtp_password", smtp_password.strip(), user.id)
    session.commit()
    appsettings.load(session)
    return RedirectResponse("/admin/configuracion?ok=" + quote("Correo actualizado") + "#correo", status_code=303)


@router.post("/configuracion/correo/probar")
def settings_mail_test(user: User = Depends(permiso("admin_correo", "editar"))):
    """Prueba la conexión e inicio de sesión con lo GUARDADO, sin enviar correos."""
    from ..services.mailer import probar_conexion
    ok, msg = probar_conexion()
    return RedirectResponse("/admin/configuracion?" + ("ok=" if ok else "err=") + quote(msg) + "#correo",
                            status_code=303)


@router.post("/configuracion/correo-diario/interruptor")
def cal_mailing_toggle(request: Request,
                       user: User = Depends(permiso("admin_correo_diario", "editar")),
                       session: Session = Depends(get_session)):
    """Enciende / apaga el envío automático del mailing diario (L-V, hora configurable).
    Toma el estado actual y lo invierte. Sin reinicio: el scheduler lee el
    valor en cada ejecución. Devuelve JSON si la petición viene por fetch
    (toggle dinámico) o redirige si viene por submit tradicional."""
    enabled_now = appsettings.get_bool("mailing_daily_enabled")
    new_value = "false" if enabled_now else "true"
    _set_setting(session, "mailing_daily_enabled", new_value, user.id)
    session.commit()
    appsettings.load(session)
    msg = "Mailing diario ACTIVADO" if new_value == "true" else "Mailing diario PAUSADO"

    # Si la llamada es por fetch (JSON/XHR), responder liviano para el toggle en vivo.
    accept = request.headers.get("accept", "")
    xrw = request.headers.get("x-requested-with", "")
    if "application/json" in accept or xrw.lower() == "xmlhttprequest" or \
       request.headers.get("sec-fetch-mode") == "cors" or \
       request.headers.get("sec-fetch-dest") == "empty":
        from fastapi.responses import JSONResponse
        return JSONResponse({"enabled": new_value == "true", "message": msg})

    return RedirectResponse(f"/admin/configuracion?ok={quote(msg)}#correo-diario", status_code=303)


@router.post("/calendario/mailing-diario/probar")
def cal_mailing_daily_test(user: User = Depends(permiso("admin_calendario", "editar")),
                           session: Session = Depends(get_session)):
    """Botón "Enviar correo diario": envía YA el correo de hoy (mismo contenido,
    asunto y código que el automático) a los destinatarios activos configurados en
    Configuración → Correo diario (la pantalla pide confirmación)."""
    from ..services.scheduler import build_daily_mail
    events, html = build_daily_mail(session)
    ids = appsettings.get_ids("mailing_daily_recipients")
    correos = [e for e in session.exec(select(User.email).where(User.id.in_(ids), User.is_active == True)).all()] if ids else []  # noqa: E712
    would = len(correos)
    if not correos:
        return RedirectResponse("/admin/calendario?err=" + quote(
            "El correo diario no tiene destinatarios: configúralos en Configuración → Correo diario"), status_code=303)
    para, a_quien = correos, f"Enviado a los {would} destinatario(s) del correo diario"
    log = send_email(session, appsettings.get("mailing_subject"), para, html)
    logs.info("correo.diario", "MAIL-014", f"Envío manual del correo diario por el admin {user.id} a los "
              f"{len(para)} destinatario(s): estado {log.status}, "
              f"{len(events)} evento(s) hoy, el automático iría a {would} destinatario(s)")
    status = {"sent": a_quien, "mockup": "Guardado como mockup (SMTP sin configurar)"}.get(
        log.status, "Error al enviar: revisa Admin → Logs o el registro de envíos")
    estado = "encendido" if appsettings.get_bool("mailing_daily_enabled") else "pausado"
    msg = (f"Correo diario: {status}. Hoy hay {len(events)} evento(s). "
           f"El automático de las {appsettings.get('mailing_daily_hora')} está {estado} y saldría a {would} destinatario(s)"
           + ("" if events else " (hoy no saldría: sin eventos)"))
    key = "ok" if log.status != "error" else "err"
    return RedirectResponse(f"/admin/calendario?{key}={quote(msg)}", status_code=303)


@router.post("/configuracion/correo-diario")
def cal_mailing_daily_recipients(recipient_ids: list[int] = Form(default=[]),
                                 mailing_subject: str = Form(""), mailing_daily_hora: str = Form(""),
                                 user: User = Depends(permiso("admin_correo_diario", "editar")),
                                 session: Session = Depends(get_session)):
    """Guarda el asunto, la hora y quiénes reciben el correo automático (H1).
    Solo se aceptan usuarios activos; ninguno seleccionado = no se envía a nadie."""
    hora = mailing_daily_hora.strip()[:5]
    if hora:
        if not appsettings.CATALOG["mailing_daily_hora"][0](hora):
            return RedirectResponse("/admin/configuracion?err=" + quote("La hora debe tener el formato HH:MM (24 horas), por ejemplo 07:30") + "#correo-diario",
                                    status_code=303)
        _set_setting(session, "mailing_daily_hora", hora, user.id)
    if mailing_subject.strip():
        _set_setting(session, "mailing_subject", mailing_subject.strip()[:200], user.id)
    ids = sorted(set(recipient_ids))
    if ids:
        ids = sorted(session.exec(
            select(User.id).where(User.id.in_(ids), User.is_active == True)  # noqa: E712
        ).all())
    _set_setting(session, "mailing_daily_recipients", ",".join(str(i) for i in ids), user.id)
    session.commit()
    appsettings.load(session)
    from ..services.scheduler import reprogramar_diario
    reprogramar_diario()                      # la nueva hora aplica de inmediato, sin reiniciar
    msg = (f"Correo diario: {len(ids)} destinatario(s) guardado(s), sale a las {appsettings.get('mailing_daily_hora')}" if ids
           else "Correo diario sin destinatarios: no se enviará a nadie")
    return RedirectResponse(f"/admin/configuracion?ok={quote(msg)}#correo-diario", status_code=303)


# --------------------------------------------------------------------------- #
# Logs: archivos diarios data/logs/intranet-xm-AAAA-MM-DD.log (app/logs.py)
# --------------------------------------------------------------------------- #
_LOG_LINES = (50, 200, 500, 1000)


def _log_day(dia: str, days: list) -> date:
    try:
        return date.fromisoformat(dia)          # valida el formato: nunca una ruta libre
    except ValueError:
        return days[0] if days else logs._now().date()


@router.get("/logs")
def logs_admin(request: Request, dia: str = "", nivel: list[str] = Query(default=[]),
               q: str = "", n: int = 200, user: User = Depends(permiso("admin_logs", "ver"))):
    days = logs.available_days()
    day = _log_day(dia, days)
    levels = {lv for lv in nivel if lv in logs.LEVELS}
    n = n if n in _LOG_LINES else 200
    rows = list(logs.read(day, levels=levels or None, text=q[:200], limit=n))
    return render(request, "admin/logs.html", user=user, days=days, day=day, rows=rows,
                  levels=logs.LEVELS, selected=levels, q=q, n=n, line_options=_LOG_LINES,
                  counts=logs.level_counts(day), codes=logs.CODES,
                  res=logs.resumen(day, levels=levels or None, text=q[:200]),
                  file_name=logs.file_for(day).name)


@router.get("/logs/descargar")
def logs_download(dia: str, user: User = Depends(permiso("admin_logs", "ver"))):
    try:
        day = date.fromisoformat(dia)
    except ValueError:
        raise HTTPException(status_code=400, detail="Fecha inválida")
    path = logs.file_for(day)
    if not path.exists():
        raise HTTPException(status_code=404, detail="No hay log para ese día")
    return Response(path.read_bytes(), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{path.name}"'})


# --------------------------------------------------------------------------- #
# Roles y permisos (tbl_rol, tbl_rol_permiso; regla en app/permisos.py y app/auth.py)
# --------------------------------------------------------------------------- #
def _roles_redirect(msg: str, rol: int = 0, err: bool = False) -> RedirectResponse:
    q = f"rol={int(rol)}&" if rol else ""
    return RedirectResponse(f"/admin/roles?{q}{'err' if err else 'ok'}={quote(msg)}", status_code=303)


def _get_rol(session: Session, rol_id: int):
    from ..models import Rol
    rol = session.get(Rol, rol_id)
    if rol is None:
        raise HTTPException(status_code=404, detail="Rol no encontrado")
    return rol


def _exigir_rol_editable(actor: User, rol, accion: str) -> None:
    if not puede_editar_rol(actor, rol.rol_id):
        logs.warn("acceso.rol", "AUTH-003", f"Usuario {actor.id} (rol {actor.rol_id}) "
                  f"intentó {accion} el rol {rol.rol_nombre} (id {rol.rol_id})")
        raise HTTPException(status_code=403, detail="No puedes editar este rol")


def _validar_rol(nombre: str, excluir: int = 0) -> Optional[str]:
    """Error del nombre de un rol (None si es válido). El rango no se elige: es
    el id que la base asigna (siempre el siguiente)."""
    if not nombre:
        return "El nombre del rol es obligatorio"
    if any(r["nombre"].strip().lower() == nombre.lower() and c != excluir for c, r in permisos.roles().items()):
        return f"Ya existe un rol llamado “{nombre}”"
    return None


def _permisos_resultantes(actor: User, rol_id: int, marcados: list) -> set:
    """Cómo quedaría la matriz del rol al guardar (misma regla que _guardar_permisos)."""
    mios = permisos.de_rol(actor.rol_id)
    antes = permisos.de_rol(rol_id) if rol_id else set()
    return (permisos.normalizar(marcados) & mios) | (antes - mios)


def _guardar_permisos(session: Session, actor: User, rol, marcados: list) -> tuple:
    """Reemplaza la matriz del rol. Sin escalamiento: el actor solo da o quita
    permisos que él mismo tiene; los demás del rol se conservan. Devuelve
    (agregados, quitados)."""
    from ..models import RolPermiso
    mios = permisos.de_rol(actor.rol_id)
    antes = permisos.de_rol(rol.rol_id)
    nuevos = (permisos.normalizar(marcados) & mios) | (antes - mios)
    for p in session.exec(select(RolPermiso).where(RolPermiso.rol_id == rol.rol_id)).all():
        session.delete(p)
    session.flush()
    for p in sorted(nuevos):
        mod, acc = p.split(":")
        session.add(RolPermiso(rol_id=rol.rol_id, rpe_modulo=mod, rpe_accion=acc))
    return sorted(nuevos - antes), sorted(antes - nuevos)


@router.get("/roles")
def roles_admin(request: Request, rol: int = 0, nuevo: int = 0,
                user: User = Depends(permiso("admin_roles", "ver")),
                session: Session = Depends(get_session)):
    """Lista de roles a la izquierda; a la derecha, la matriz del rol elegido o,
    con ?nuevo=1, la matriz vacía para crear un rol en un solo paso."""
    from ..models import User as U
    todos = permisos.roles()
    propio = user.rol_id
    # Estándar del sistema: lo más reciente primero (el rol con id mayor arriba).
    visibles = sorted((c for c in todos if puede_editar_rol(user, c) or c == propio),
                      key=lambda c: todos[c]["id"], reverse=True)
    creando = bool(nuevo) and permisos.tiene(user, "admin_roles", "crear")
    sel = None if creando else (rol if rol in visibles else
                                next((c for c in visibles if puede_editar_rol(user, c)), propio))
    usuarios = {c: len(session.exec(select(U.id).where(U.rol_id == c)).all()) for c in visibles}
    return render(request, "admin/roles.html", user=user, roles=todos, visibles=visibles, sel=sel,
                  creando=creando, editable=creando or (sel is not None and puede_editar_rol(user, sel)),
                  sel_perms=set() if creando else permisos.de_rol(sel),
                  mis_perms=permisos.de_rol(user.rol_id), usuarios=usuarios,
                  acciones=permisos.ACCIONES, accion_label=permisos.ACCION_LABEL,
                  propio_id=user.rol_id)


@router.post("/roles/crear")
def roles_create(nombre: str = Form(""), perm: list[str] = Form(default=[]),
                 user: User = Depends(permiso("admin_roles", "crear")),
                 session: Session = Depends(get_session)):
    """Crea un rol CON sus permisos en un solo paso: nombre y matriz marcada.
    Su rango es el id que asigna la base (el siguiente: siempre menor rango que
    todos los existentes)."""
    from ..models import Rol
    nombre = " ".join(nombre.split())[:80]
    err = _validar_rol(nombre)
    if err:
        return RedirectResponse(f"/admin/roles?nuevo=1&err={quote(err)}", status_code=303)
    if not _permisos_resultantes(user, 0, perm):
        return RedirectResponse("/admin/roles?nuevo=1&err=" + quote("Marca al menos un permiso para crear el rol"),
                                status_code=303)
    rol = Rol(rol_nombre=nombre)
    session.add(rol)
    session.flush()
    agregados, _ = _guardar_permisos(session, user, rol, perm)
    session.commit()
    permisos.load(session)
    logs.info("roles", "ROL-002", f"Usuario {user.id} creó el rol {nombre} (id {rol.rol_id}) con "
              f"{len(agregados)} permiso(s): {', '.join(agregados)}")
    return _roles_redirect(f"Rol “{nombre}” creado con {len(agregados)} permiso(s)", rol.rol_id)


@router.post("/roles/{rol_id}/permisos")
def roles_save(rol_id: int, perm: list[str] = Form(default=[]), nombre: str = Form(""),
               user: User = Depends(permiso("admin_roles", "editar")),
               session: Session = Depends(get_session)):
    """Guarda un rol: permisos y, en los roles creados (no los base), también el
    nombre. El rango (id) no cambia."""
    rol = _get_rol(session, rol_id)
    _exigir_rol_editable(user, rol, "editar")
    if not _permisos_resultantes(user, rol.rol_id, perm):
        return _roles_redirect("El rol debe tener al menos un permiso: marca alguno antes de guardar", rol.rol_id, err=True)
    cambios = []
    if not permisos.es_base(rol.rol_id) and nombre.strip():
        nuevo_nombre = " ".join(nombre.split())[:80]
        err = _validar_rol(nuevo_nombre, excluir=rol.rol_id)
        if err:
            return _roles_redirect(err, rol.rol_id, err=True)
        if nuevo_nombre != rol.rol_nombre:
            cambios.append(f"{rol.rol_nombre} -> {nuevo_nombre}")
            rol.rol_nombre = nuevo_nombre
            session.add(rol)
    added, removed = _guardar_permisos(session, user, rol, perm)
    session.commit()
    permisos.load(session)
    logs.info("roles", "ROL-001", f"Usuario {user.id} actualizó el rol {rol.rol_nombre} (id {rol.rol_id}): "
              f"+[{', '.join(added)}] -[{', '.join(removed)}]" + (f" · {cambios[0]}" if cambios else ""))
    return _roles_redirect(f"Rol “{rol.rol_nombre}” guardado ({len(added)} permisos agregados, "
                           f"{len(removed)} quitados)", rol.rol_id)


@router.post("/roles/{rol_id}/borrar")
def roles_delete(rol_id: int, user: User = Depends(permiso("admin_roles", "eliminar")),
                 session: Session = Depends(get_session)):
    from ..models import RolPermiso
    rol = _get_rol(session, rol_id)
    _exigir_rol_editable(user, rol, "eliminar")
    if permisos.es_base(rol.rol_id):
        return _roles_redirect("Los roles base no se eliminan", rol.rol_id, err=True)
    en_uso = len(session.exec(select(User.id).where(User.rol_id == rol.rol_id)).all())
    if en_uso:
        return _roles_redirect(f"El rol tiene {en_uso} usuario(s): cámbiales el rol antes de eliminarlo",
                               rol.rol_id, err=True)
    for p in session.exec(select(RolPermiso).where(RolPermiso.rol_id == rol_id)).all():
        session.delete(p)
    session.delete(rol)
    session.commit()
    permisos.load(session)
    logs.info("roles", "ROL-003", f"Usuario {user.id} eliminó el rol {rol.rol_nombre} (id {rol.rol_id})")
    return _roles_redirect(f"Rol “{rol.rol_nombre}” eliminado")
