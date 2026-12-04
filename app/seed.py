"""Arranque de datos que NO pueden ir en SQL fijo. Idempotente.

Todo lo demás (configuración, prompt, preguntas rápidas, datos de prueba) vive en
`migraciones/` (estructura) y `seeds/` (datos base): un solo punto de verdad.

Aquí solo:
- `secret_key`: la fila la crea el seed vacía; aquí se le genera un valor
  aleatorio la primera vez.
- Usuarios y administradores: viven SOLO en la tabla `users` (la cuenta inicial la
  crea `seeds/20261126_insert_datos_iniciales.sql`; los demás, la app). Aquí solo se avisa si no hay
  ningún administrador activo.
- Colaboradores desde `data/usuarios_xmisa.csv`, solo si el archivo existe (no se
  versiona: datos personales).
"""
import secrets
from pathlib import Path

from sqlmodel import Session, select

from . import logs
from .database import new_session
from .models import Role, Setting, User, now

USERS_CSV = Path("data") / "usuarios_xmisa.csv"


class SeedError(RuntimeError):
    """No se pudo completar el arranque de datos (configuración faltante)."""


def _setting_value(session: Session, key: str) -> str:
    row = session.get(Setting, key)
    if row is None:
        raise SeedError(f"Falta la clave '{key}' en settings: aplique las migraciones "
                        "(python -m app.migrate)")
    return row.value or ""


def ensure_secret_key(session: Session) -> None:
    row = session.get(Setting, "secret_key")
    if row is None:
        raise SeedError("Falta la clave 'secret_key' en settings: aplique las migraciones "
                        "(python -m app.migrate)")
    if not (row.value or "").strip():
        from . import auditoria
        auditoria.registrar(session, "secret_key", "", "generada", None, "sistema")
        row.value = secrets.token_hex(32)
        row.updated_at = now()
        session.add(row)
        session.commit()
        logs.info("seed", "SYS-001", "secret_key generada")


def ensure_calendario_publico_clave(session: Session) -> None:
    """Clave del enlace público del calendario: se genera si está vacía (tarea 1962)."""
    row = session.get(Setting, "calendario_publico_clave")
    if row is not None and not (row.value or "").strip():
        from . import auditoria
        auditoria.registrar(session, "calendario_publico_clave", "", "generada", None, "sistema")
        row.value = secrets.token_urlsafe(24)
        row.updated_at = now()
        session.add(row)
        session.commit()
        logs.info("seed", "SYS-001", "Clave del enlace público del calendario generada")


def check_admins(session: Session) -> None:
    """El acceso vive solo en la tabla `users`: la app no crea administradores.
    Si no hay ninguno activo, lo avisa en el log (ver docs/Autenticacion-y-sesion.md)."""
    if not session.exec(select(User.id).where(User.rol_id.in_([Role.superadmin, Role.admin]),
                                              User.is_active == True).limit(1)).first():  # noqa: E712
        logs.critical("seed", "AUTH-002",
                      "No hay ningún usuario administrador activo en la tabla users",
                      "Aplicar los seeds (python -m app.migrate) o crearlo por base "
                      "de datos (docs/Autenticacion-y-sesion.md)")
    elif not session.exec(select(User.id).where(User.rol_id == Role.superadmin,
                                                User.is_active == True).limit(1)).first():  # noqa: E712
        logs.critical("seed", "AUTH-004", "No hay ningún Superadministrador activo")


def seed_collaborators(session: Session) -> None:
    """Carga colaboradores desde data/usuarios_xmisa.csv (si existe). Solo crea los
    correos que aún no existen."""
    if not USERS_CSV.exists():
        return
    try:
        from .services.user_import import read_user_rows, import_users
        rows = read_user_rows(USERS_CSV.name, USERS_CSV.read_bytes())
        import_users(session, rows)
    except Exception as exc:  # noqa: BLE001
        logs.warn("seed", "SYS-003", f"Colaboradores omitidos: {type(exc).__name__}: {exc}")


def seed() -> None:
    with new_session() as session:
        ensure_secret_key(session)
        ensure_calendario_publico_clave(session)
        check_admins(session)
        seed_collaborators(session)


if __name__ == "__main__":
    from .database import init_db
    init_db()
    seed()
    print("Datos iniciales verificados.")
