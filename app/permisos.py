"""Roles y permisos por módulo (RBAC) de PULSE.

- Roles: tabla `tbl_rol`. El rango es el id: 1 = mayor rango. El rol 1
  (Superadministrador) tiene SIEMPRE todos los permisos y es el único que ve y
  restaura lo eliminado. Todo lo demás (incluida la parte técnica: correo, IA,
  entorno, logs) se concede a los demás roles desde la matriz de permisos.
- Permisos: tabla `tbl_rol_permiso` (rol, módulo, acción). Los módulos son los
  del menú (MODULOS) y las acciones, ver / crear / editar / eliminar.
- Se recargan en cada petición (`load`, desde `auth.require_user`): un cambio en
  la matriz se ve con un refresh, sin reiniciar y en todas las réplicas.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Set

from sqlmodel import Session, select

ACCIONES = ("ver", "crear", "editar", "eliminar")
ACCION_LABEL = {"ver": "Ver", "crear": "Crear", "editar": "Editar", "eliminar": "Eliminar"}
SOLO_SUPERADMIN = "superadmin:*"     # marca de las rutas técnicas (require_superadmin)
NIVEL_SUPERADMIN = 1
# Roles base: los ids 1, 2 y 3 (la migración base los crea con id fijo). No se
# eliminan ni se les cambia el nombre. Todo se decide por el id: no hay columna aparte.
ULTIMO_ID_BASE = 3


def es_base(rol_id: int) -> bool:
    return rol_id <= ULTIMO_ID_BASE

# Catálogo de módulos = menú literal. `acciones` son las que tienen sentido en el
# módulo. `ruta`, `icono` y `descripcion` arman el menú y los accesos de Inicio.
MODULOS: List[dict] = [
    # Administración: en orden de dependencia (sin configuración no hay correo;
    # sin roles no se crean usuarios; sin documentos el asistente no responde).
    # Configuración es una sola entrada del menú con tres permisos (uno por card).
    {"codigo": "admin_config", "nombre": "Configuración", "matriz": "Configuración · Aplicación",
     "grupo": "Administración", "acciones": ("ver", "editar"),
     "ruta": "/admin/configuracion", "icono": "settings",
     "descripcion": "Entorno, nombre de la app y URL base."},
    {"codigo": "admin_correo", "nombre": "Configuración · Correo (SMTP)", "grupo": "Administración",
     "acciones": ("ver", "editar"), "ruta": "/admin/configuracion#correo", "icono": "settings",
     "padre": "admin_config", "menu": False,
     "descripcion": "Cuenta de correo con la que salen el mailing y las notificaciones."},
    {"codigo": "admin_correo_diario", "nombre": "Configuración · Correo diario", "grupo": "Administración",
     "acciones": ("ver", "editar"), "ruta": "/admin/configuracion#correo-diario", "icono": "settings",
     "padre": "admin_config", "menu": False,
     "descripcion": "Correo automático de cada día: activo o pausado, hora, asunto y destinatarios."},
    {"codigo": "admin_adjuntos", "nombre": "Configuración · Archivos adjuntos", "grupo": "Administración",
     "acciones": ("ver", "editar"), "ruta": "/admin/configuracion#adjuntos", "icono": "settings",
     "padre": "admin_config", "menu": False,
     "descripcion": "Tipos y pesos de archivo del asistente, el mailing y la base de conocimiento."},
    {"codigo": "admin_limites", "nombre": "Configuración · Límites de uso", "grupo": "Administración",
     "acciones": ("ver", "editar"), "ruta": "/admin/configuracion#limites", "icono": "settings",
     "padre": "admin_config", "menu": False,
     "descripcion": "Largo de mensajes y riesgos, importación de usuarios y repetición del mailing."},
    {"codigo": "admin_ia_config", "nombre": "Configuración · Inteligencia artificial", "grupo": "Administración",
     "acciones": ("ver", "editar"), "ruta": "/admin/configuracion#ia", "icono": "settings",
     "padre": "admin_config", "menu": False,
     "descripcion": "Proveedor y llave de IA, costos y límites por usuario."},
    {"codigo": "admin_roles", "nombre": "Roles y permisos", "grupo": "Administración", "acciones": ACCIONES,
     "ruta": "/admin/roles", "icono": "edit",
     "descripcion": "Qué puede ver y hacer cada rol."},
    {"codigo": "admin_usuarios", "nombre": "Usuarios", "grupo": "Administración", "acciones": ACCIONES,
     "ruta": "/admin/usuarios", "icono": "users",
     "descripcion": "Cuentas, rol, contraseñas y acceso al asistente."},
    {"codigo": "admin_kb", "nombre": "Base de conocimiento", "grupo": "Administración", "acciones": ACCIONES,
     "ruta": "/admin/kb", "icono": "book",
     "descripcion": "Documentos del asistente, prompt y preguntas rápidas."},
    {"codigo": "admin_calendario", "nombre": "Calendario y mailing", "grupo": "Administración",
     "acciones": ACCIONES, "ruta": "/admin/calendario", "icono": "megaphone",
     "descripcion": "Eventos, carga con IA y mailing (enviar y destinatarios = editar)."},
    # Control: seguimiento del uso y del funcionamiento.
    {"codigo": "admin_panel", "nombre": "Panel", "grupo": "Control", "acciones": ("ver",),
     "ruta": "/admin", "icono": "chart",
     "descripcion": "Resumen de la intranet: usuarios, eventos, documentos y consumo de IA."},
    {"codigo": "admin_ia", "nombre": "Consumo de IA", "grupo": "Control", "acciones": ("ver",),
     "ruta": "/admin/ia", "icono": "chart",
     "descripcion": "Tokens y costo por usuario, por sección y por modelo."},
    {"codigo": "admin_logs", "nombre": "Logs", "grupo": "Control", "acciones": ("ver",),
     "ruta": "/admin/logs", "icono": "search",
     "descripcion": "Registro de eventos del sistema por día, con filtros y descarga."},
    # Operación: el trabajo diario.
    {"codigo": "calendario", "nombre": "Calendario", "grupo": "Operación", "acciones": ("ver",),
     "ruta": "/calendario", "icono": "calendar",
     "descripcion": "Puntos de control y compromisos del mes, día por día, con festivos."},
    {"codigo": "asistente", "nombre": "Asistente Virtual (IA)", "grupo": "Operación", "acciones": ("ver",),
     "ruta": "/asistente", "icono": "bot",
     "descripcion": "Consulta el modelo de ejecución XM, redacta riesgos y genera actas."},
    {"codigo": "notificaciones", "nombre": "Notificaciones", "grupo": "Operación", "acciones": ("ver",),
     "ruta": "/notificaciones", "icono": "bell",
     "descripcion": "Avisos de la intranet."},
]
# Orden de las secciones del menú y de la matriz de permisos.
GRUPOS = ("Administración", "Control", "Operación")
MODULO = {m["codigo"]: m for m in MODULOS}


def menu_visibles(perms: Set[str]) -> Set[str]:
    """Módulos del menú que el rol ve: los que puede ver, y los padres de un
    submódulo que puede ver (p. ej. Configuración si solo tiene Correo)."""
    out = {m["codigo"] for m in MODULOS if m.get("menu", True) and f"{m['codigo']}:ver" in perms}
    out |= {m["padre"] for m in MODULOS if m.get("padre") and f"{m['codigo']}:ver" in perms}
    return out
PERMISOS_VALIDOS = {f"{m['codigo']}:{a}" for m in MODULOS for a in m["acciones"]}

# Snapshot en memoria, reemplazado de una sola vez en cada carga.
_state: Dict[str, dict] = {"roles": {}, "perms": {}}


def load(session: Session) -> None:
    """Recarga roles y permisos (dos consultas pequeñas)."""
    from .models import Rol, RolPermiso
    # Todo por id: el rango ("nivel") de un rol es su id (1 = mayor rango) y el
    # usuario guarda ese id (users.rol_id). Renombrar un rol no cambia nada.
    roles = {r.rol_id: {"id": r.rol_id, "nombre": r.rol_nombre, "nivel": r.rol_id,
                        "base": es_base(r.rol_id)}
             for r in session.exec(select(Rol)).all()}
    perms: Dict[int, Set[str]] = {k: set() for k in roles}
    for p in session.exec(select(RolPermiso)).all():
        if p.rol_id in perms:
            perms[p.rol_id].add(f"{p.rpe_modulo}:{p.rpe_accion}")
    _state.update(roles=roles, perms=perms)


def id_(rol) -> int:
    """Id de rol como entero, venga como int, Role o texto numérico."""
    try:
        return int(getattr(rol, "value", rol))
    except (TypeError, ValueError):
        return 0


def roles() -> Dict[int, dict]:
    return _state["roles"]


def nivel(rol) -> int:
    """Rango del rol (= su id); un rol desconocido es el de menos privilegios."""
    r = _state["roles"].get(id_(rol))
    return r["nivel"] if r else 99


def nombre(rol) -> str:
    r = _state["roles"].get(id_(rol))
    return r["nombre"] if r else f"Rol {id_(rol)}"


def es_superadmin(rol) -> bool:
    return id_(rol) == NIVEL_SUPERADMIN


def de_rol(rol) -> Set[str]:
    """Permisos efectivos de un rol ('modulo:accion')."""
    if es_superadmin(rol):
        return set(PERMISOS_VALIDOS)
    return set(_state["perms"].get(id_(rol), set()))


def tiene(user, modulo: str, accion: str = "ver") -> bool:
    return bool(user) and f"{modulo}:{accion}" in de_rol(user.rol_id)


def normalizar(marcados: List[str]) -> Set[str]:
    """Valida los checks recibidos y aplica la regla: cualquier acción implica 'ver'."""
    out = {p for p in marcados if p in PERMISOS_VALIDOS}
    for p in list(out):
        mod = p.split(":")[0]
        out.add(f"{mod}:ver")
    return out


def modulos_visibles(user) -> List[dict]:
    return [m for m in MODULOS if tiene(user, m["codigo"], "ver")]


# --------------------------------------------------------------------------- #
# Formularios que la pantalla oculta: se derivan de las propias rutas POST (su
# dependencia `permiso(...)` o `require_superadmin`), así que no hay una
# segunda lista que mantener. El backend igual responde 403.
# --------------------------------------------------------------------------- #
_rutas_post: Optional[list] = None


def _permiso_de(dependant) -> Optional[str]:
    for d in dependant.dependencies:
        marca = getattr(d.call, "permiso", None)
        if marca:
            return marca
        hallado = _permiso_de(d)
        if hallado:
            return hallado
    return None


def rutas_post() -> list:
    """[(regex de la ruta, permiso)] de todas las rutas POST protegidas."""
    global _rutas_post
    if _rutas_post is None:
        import re
        from fastapi.routing import APIRoute
        from .routers import account, admin, auth_routes, pages
        out = []
        rutas = [r for m in (account, admin, auth_routes, pages) for r in m.router.routes]
        for r in rutas:
            if isinstance(r, APIRoute) and "POST" in r.methods:
                marca = _permiso_de(r.dependant)
                if marca:
                    out.append(("^" + re.sub(r"\{[^}]+\}", "[^/]+", r.path) + "$", marca))
        _rutas_post = out
    return _rutas_post


def formularios_negados(user) -> List[str]:
    """Regex de las rutas POST que el usuario NO puede usar (para ocultarlas)."""
    if user is None:
        return []
    mios = de_rol(user.rol_id)
    sup = es_superadmin(user.rol_id)
    return [rx for rx, marca in rutas_post()
            if not (sup if marca == SOLO_SUPERADMIN else marca in mios)]
