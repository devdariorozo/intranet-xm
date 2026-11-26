"""Motor de base de datos, pool de conexiones y sesiones (SQLModel / SQLAlchemy).

Regla de uso de conexiones (alto rendimiento con un pool pequeño):
    tomar conexión -> consultar -> SOLTAR la conexión -> trabajo lento (SMTP, IA,
    archivos) con los datos ya obtenidos -> tomar otra conexión solo para guardar.

Nunca se retiene una conexión mientras se espera a un servicio externo. Para eso
existe `release(session)`: confirma la transacción y devuelve la conexión al pool
sin perder los objetos ya cargados (las sesiones usan expire_on_commit=False).
"""
from pathlib import Path

from sqlalchemy import column, select, table
from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel, Session, create_engine

from . import appsettings, logs
from .config import settings

_db_url = settings.resolved_database_url

# Asegura la carpeta data/ para SQLite
if _db_url.startswith("sqlite"):
    Path("data").mkdir(exist_ok=True)

_is_sqlite = _db_url.startswith("sqlite")
connect_args = {"check_same_thread": False} if _is_sqlite else {}

# Tope de conexiones simultáneas a la base (política DevOps: máximo 20 por proyecto).
POOL_MAX_TOTAL = 20

# Claves de `settings` que configuran el pool (valores y descripción en el seed
# seeds/20261126_insert_datos_iniciales.sql; validación en appsettings.CATALOG).
# Excepción documentada (política de configuración dinámica, sección 8): el pool se
# arma al arrancar; un cambio en estas claves aplica al reiniciar la app.
POOL_KEYS = ("db_pool_size", "db_max_overflow", "db_pool_timeout",
             "db_pool_recycle", "db_pool_pre_ping")


def _read_pool_settings() -> dict:
    """Lee y valida la configuración del pool desde `settings` con una conexión de
    un solo uso (sin pool). Sin valores en código: si faltan o son inválidos, la
    app no arranca y dice qué corregir."""
    boot = create_engine(_db_url, poolclass=NullPool, connect_args=connect_args)
    t = table("settings", column("key"), column("value"))
    try:
        with boot.connect() as conn:
            rows = dict(conn.execute(select(t.c.key, t.c.value).where(t.c.key.in_(POOL_KEYS))).all())
    except Exception as exc:  # noqa: BLE001
        raise appsettings.ConfigError(
            f"No se pudo leer la configuración del pool en settings ({type(exc).__name__}): "
            "aplique las migraciones (python -m app.migrate)") from exc
    finally:
        boot.dispose()
    problems = [p for p in appsettings.validate(rows) if p.split(":")[0] in POOL_KEYS]
    if problems:
        raise appsettings.ConfigError("Configuración del pool inválida en settings "
                                      "(aplique las migraciones):\n  - " + "\n  - ".join(problems))
    return rows


engine_kwargs = {"echo": False, "connect_args": connect_args}
POOL_CONFIG: dict = {}
if not _is_sqlite:
    # Migraciones primero (en desarrollo se aplican; en QA/PRO se reportan): así la
    # configuración que se lee a continuación ya existe en una base nueva.
    from . import migrate
    migrate.startup()
    raw = _read_pool_settings()
    POOL_CONFIG = {
        "pool_size": int(float(raw["db_pool_size"])),
        "max_overflow": int(float(raw["db_max_overflow"])),
        "pool_timeout": int(float(raw["db_pool_timeout"])),
        "pool_recycle": int(float(raw["db_pool_recycle"])),
        "pool_pre_ping": str(raw["db_pool_pre_ping"]).strip().lower() in ("true", "1", "si", "sí", "yes", "on"),
    }
    # Política DevOps (Desarrollo 10 / BD 04): el pool no supera 20 conexiones en total.
    if POOL_CONFIG["pool_size"] + POOL_CONFIG["max_overflow"] > POOL_MAX_TOTAL:
        logs.warn("db.pool", "DB-002",
                  f"db_pool_size + db_max_overflow supera {POOL_MAX_TOTAL}: se ajusta db_max_overflow")
        POOL_CONFIG["max_overflow"] = POOL_MAX_TOTAL - POOL_CONFIG["pool_size"]
    # isolation_level=READ COMMITTED: MySQL usa REPEATABLE READ por defecto, lo que
    # hace que una conexión reutilizada del pool conserve una "foto" vieja de los
    # datos y los cambios (p. ej. el system prompt) tarden en verse. Con READ
    # COMMITTED cada lectura ve siempre lo último confirmado, de forma inmediata.
    engine_kwargs.update(isolation_level="READ COMMITTED", **POOL_CONFIG)
    logs.info("db.pool", "DB-001", "Pool: " + ", ".join(f"{k}={v}" for k, v in POOL_CONFIG.items()))
engine = create_engine(_db_url, **engine_kwargs)


def init_db() -> None:
    """Respaldo de las migraciones: crea las tablas del modelo que falten (no
    modifica existentes). En SQLite (pruebas) además carga los datos base de
    migraciones/ (settings y preguntas rápidas)."""
    from . import models  # noqa: F401
    SQLModel.metadata.create_all(engine)
    if _is_sqlite:
        from . import migrate
        migrate.apply_data_sqlite(engine)


def new_session() -> Session:
    """Sesión corta. Los objetos siguen usables después de `commit()`/`release()`
    sin volver a consultar la base (expire_on_commit=False)."""
    return Session(engine, expire_on_commit=False)


def release(session: Session) -> None:
    """Devuelve la conexión al pool ya, sin cerrar la sesión: confirma lo pendiente
    y termina la transacción. Llamar ANTES de cualquier trabajo lento (SMTP, IA,
    lectura de archivos). Si después se vuelve a usar la sesión, toma una conexión
    nueva del pool solo por lo que dure esa operación."""
    session.commit()


def get_session():
    """Dependency de FastAPI: una sesión por request; la conexión se toma en la
    primera consulta y vuelve al pool en cada commit/release y al cerrar."""
    with new_session() as session:
        yield session
