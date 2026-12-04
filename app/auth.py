"""Autenticación por sesión de cookie firmada + hashing de contraseñas."""
import math
import re
from datetime import timedelta
from typing import Optional, Tuple

import bcrypt
from fastapi import Depends, HTTPException, Request, status
from sqlmodel import Session, select

from .database import get_session
from . import permisos
from .models import User, Role, now

SESSION_USER_KEY = "user_id"

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_BYTES = 72          # límite de bcrypt

# Política de contraseñas: ÚNICA fuente. La usan el servidor (validate_password)
# y la pantalla (lista de chequeo en vivo, app/static/js/password.js), así que
# nunca divergen. Los patrones son válidos en Python y en JavaScript.
PASSWORD_RULES = [
    {"id": "longitud", "texto": f"Mínimo {PASSWORD_MIN_LENGTH} caracteres", "patron": r"^[\s\S]{%d,}$" % PASSWORD_MIN_LENGTH},
    {"id": "mayuscula", "texto": "Una letra mayúscula", "patron": r"[A-ZÁÉÍÓÚÜÑ]"},
    {"id": "minuscula", "texto": "Una letra minúscula", "patron": r"[a-záéíóúüñ]"},
    {"id": "numero", "texto": "Un número", "patron": r"[0-9]"},
    {"id": "especial", "texto": "Un carácter especial (ej. # $ % & * ! @)", "patron": r"[^A-Za-z0-9ÁÉÍÓÚÜÑáéíóúüñ\s]"},
]


def password_faltantes(plain: str) -> list:
    """Reglas que la contraseña NO cumple (lista vacía = válida)."""
    plain = plain or ""
    return [r["texto"] for r in PASSWORD_RULES if not re.search(r["patron"], plain)]


def validate_password(plain: str) -> Optional[str]:
    """Mensaje de error si la contraseña no cumple la política, o None.
    Ejemplo válido: Ejemplo#2026."""
    faltan = password_faltantes(plain)
    if faltan:
        return "La contraseña no cumple: " + ", ".join(f.lower() if i else f for i, f in enumerate(faltan)) + "."
    if len((plain or "").encode("utf-8")) > PASSWORD_MAX_BYTES:
        return f"La contraseña es demasiado larga (máximo {PASSWORD_MAX_BYTES} bytes)."
    return None


def _to_bytes(plain: str) -> bytes:
    # bcrypt admite máximo 72 bytes; truncar de forma segura si excede.
    return plain.encode("utf-8")[:72]


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(_to_bytes(plain), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_to_bytes(plain), hashed.encode("utf-8"))
    except Exception:
        return False


def minutos_restantes(user: User) -> int:
    """Minutos que le faltan al bloqueo de la cuenta (0 = no está bloqueada)."""
    if not user.login_bloqueado_hasta:
        return 0
    seg = (user.login_bloqueado_hasta - now()).total_seconds()
    return math.ceil(seg / 60) if seg > 0 else 0


def authenticate(session: Session, email: str, password: str) -> Tuple[Optional[User], int]:
    """Valida correo y contraseña con bloqueo por intentos fallidos (por cuenta).

    Devuelve (usuario, 0) si entra; (None, minutos) si la cuenta está bloqueada;
    (None, 0) si el correo o la contraseña no coinciden. Tras `login_intentos_max`
    fallos seguidos la cuenta queda bloqueada `login_bloqueo_minutos` (Configuración
    → Aplicación), incluso con la contraseña correcta. Entrar pone el contador en 0."""
    from . import appsettings, logs
    user = session.exec(select(User).where(User.email == email.strip().lower())).first()
    if not user or not user.is_active or user.deleted_at is not None:
        return None, 0
    faltan = minutos_restantes(user)
    if faltan:
        return None, faltan
    if not verify_password(password, user.password_hash):
        if user.login_bloqueado_hasta:            # el bloqueo anterior ya venció: cuenta desde cero
            user.login_bloqueado_hasta, user.login_fallidos = None, 0
        user.login_fallidos = (user.login_fallidos or 0) + 1
        bloquear = user.login_fallidos >= appsettings.get_int("login_intentos_max")
        if bloquear:
            minutos = appsettings.get_int("login_bloqueo_minutos")
            user.login_bloqueado_hasta = now() + timedelta(minutes=minutos)
            user.login_fallidos = 0
        session.add(user)
        session.commit()
        if bloquear:
            logs.warn("acceso.login", "AUTH-008",
                      f"Usuario {user.id} bloqueado {minutos} min por intentos fallidos")
            from .services.alertas import alertar
            alertar(session, "login_bloqueo",
                    f"La cuenta {user.email} quedó bloqueada {minutos} minutos por intentos fallidos de "
                    "inicio de sesión. Si no fue su titular, revisa Logs (AUTH-001). Puedes desbloquearla en Usuarios.",
                    titulo=f"Cuenta bloqueada por intentos fallidos: {user.full_name or user.email}", horas=1)
            return None, minutos
        return None, 0
    user.login_fallidos, user.login_bloqueado_hasta = 0, None
    user.last_login = now()
    session.add(user)
    session.commit()
    session.refresh(user)
    return user, 0


def desbloquear(user: User) -> None:
    """Quita el bloqueo y reinicia el contador (lo guarda quien llama)."""
    user.login_fallidos, user.login_bloqueado_hasta = 0, None


def login_session(request: Request, user: User, session: Session) -> None:
    """Abre una sesión nueva en el servidor (app/sesiones.py)."""
    from . import sesiones
    sesiones.abrir(request, session, user.id)


def logout_session(request: Request, session: Session) -> None:
    """Cierra la sesión en el servidor: esa cookie no vuelve a servir."""
    from . import sesiones
    sesiones.cerrar(request, session, "salida")


def get_current_user(
    request: Request,
    session: Session = Depends(get_session),
) -> Optional[User]:
    """Usuario actual o None (no lanza). Útil para vistas públicas. No cuenta
    como actividad del usuario."""
    from . import sesiones
    uid = sesiones.validar(request, session, actividad=False)
    if not uid:
        return None
    return session.get(User, uid)


def require_user(
    request: Request,
    session: Session = Depends(get_session),
) -> User:
    """Exige sesión vigente (no cerrada, ni inactiva, ni con el navegador
    cerrado); si no, 401 -> /login con el motivo."""
    from . import sesiones
    uid = sesiones.validar(request, session, actividad=True)
    user = session.get(User, uid) if uid else None
    if not user or not user.is_active or user.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No autenticado")
    ahora = now()
    if user.last_seen_at is None or (ahora - user.last_seen_at).total_seconds() >= 60:
        user.last_seen_at = ahora               # actividad (máx. una escritura por minuto)
        session.add(user)
        session.commit()
    permisos.load(session)        # roles y permisos al día: un cambio se ve con un refresh
    return user


def _denegar(user: User, request: Request, detalle: str) -> None:
    from . import logs
    logs.warn("acceso.rol", "AUTH-003", f"Usuario {user.id} (rol {user.rol_id}) sin permiso {detalle}: "
              f"{request.method} {request.url.path}")
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No tienes permiso para esta acción")


def require_superadmin(request: Request, user: User = Depends(require_user)) -> User:
    """Lo único exclusivo del Superadministrador (rol 1, mayor rango): ver y
    restaurar lo eliminado (usuarios, documentos, hitos). Todo lo demás se
    concede con `permiso(...)` desde la matriz de Roles y permisos."""
    if not permisos.es_superadmin(user.rol_id):
        _denegar(user, request, "de Superadministrador")
    return user


def permiso(modulo: str, accion: str = "ver"):
    """Dependencia de ruta: exige el permiso `modulo:accion` del rol del usuario
    (tbl_rol_permiso). Ej.: Depends(permiso("admin_usuarios", "crear"))."""
    def _dep(request: Request, user: User = Depends(require_user)) -> User:
        if not permisos.tiene(user, modulo, accion):
            _denegar(user, request, f"{modulo}:{accion}")
        return user
    _dep.permiso = f"{modulo}:{accion}"      # la pantalla oculta los formularios sin permiso
    return _dep


require_superadmin.permiso = permisos.SOLO_SUPERADMIN


def permiso_alguno(*pares):
    """Como `permiso`, pero basta con UNO de los pares (modulo, accion). Para
    pantallas con varias secciones, p. ej. Configuración (aplicación, correo, IA)."""
    def _dep(request: Request, user: User = Depends(require_user)) -> User:
        if not any(permisos.tiene(user, m, a) for m, a in pares):
            _denegar(user, request, " o ".join(f"{m}:{a}" for m, a in pares))
        return user
    return _dep


# --------------------------------------------------------------------------- #
# Jerarquía de roles: quién administra a quién se decide por NIVEL (tbl_rol).
# Menor nivel = más privilegios. Única fuente de la regla (el backend manda;
# las plantillas solo ocultan lo que estas funciones niegan).
# --------------------------------------------------------------------------- #
def nivel(rol) -> int:
    return permisos.nivel(rol)


def puede_administrar(actor: User, objetivo: User) -> bool:
    """Se administra (editar, desactivar, contraseña, rol, IA, eliminar) a usuarios
    del MISMO nivel o de nivel mayor (menos privilegios). Nunca a sí mismo ni a un
    nivel menor: un Administrador (2) gestiona Administradores y Colaboradores,
    pero nunca a un Superadministrador (1)."""
    return actor.id != objetivo.id and nivel(actor.rol_id) <= nivel(objetivo.rol_id)


def puede_asignar_rol(actor: User, rol) -> bool:
    """Sin escalamiento: solo roles existentes con id IGUAL o MAYOR al del rol del
    actor (el id es el rango; 1 = mayor). Ej.: el rol 3 asigna 3, 4, 5…, nunca 1
    ni 2; un Superadministrador (1) puede asignar cualquiera, incluido el 1."""
    return permisos.id_(rol) in permisos.roles() and nivel(rol) >= nivel(actor.rol_id)


def roles_asignables(actor: User) -> list:
    """Ids de rol que el actor puede asignar, del mayor al menor rango."""
    return sorted((c for c in permisos.roles() if puede_asignar_rol(actor, c)), key=nivel)


def puede_editar_rol(actor: User, rol) -> bool:
    """Editar permisos o eliminar un rol: roles de nivel IGUAL o MAYOR al propio,
    excepto el propio rol (nadie se quita permisos a sí mismo ni a sus pares por
    error) y el Superadministrador (no se edita)."""
    n = nivel(rol)
    return (n >= nivel(actor.rol_id) and permisos.id_(rol) != permisos.id_(actor.rol_id)
            and n != permisos.NIVEL_SUPERADMIN)


def es_ultimo_superadmin(session: Session, objetivo: User) -> bool:
    """True si `objetivo` es el único Superadministrador activo."""
    if not permisos.es_superadmin(objetivo.rol_id) or not objetivo.is_active:
        return False
    activos = session.exec(select(User.id).where(User.rol_id == Role.superadmin,
                                                 User.is_active == True)).all()  # noqa: E712
    return len(activos) <= 1


def exigir_administrable(actor: User, objetivo: Optional[User], accion: str) -> User:
    """Guard de las rutas de usuarios: 404 si no existe, 403 (y log AUTH-003)
    si el actor no puede administrarlo."""
    if objetivo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado")
    if not puede_administrar(actor, objetivo):
        from . import logs
        logs.warn("acceso.rol", "AUTH-003",
                  f"Usuario {actor.id} (rol {actor.rol_id}) intentó {accion} al usuario "
                  f"{objetivo.id} (rol {objetivo.rol_id})")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="No puedes administrar a este usuario")
    return objetivo
