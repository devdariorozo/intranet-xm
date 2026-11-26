"""Base de datos (MySQL): estructura en `migraciones/` y datos base en `seeds/`.

- `migraciones/`: la estructura (tablas). Cada archivo `{YYYYMMDD}_{accion}_{objeto}.sql`
  es idempotente.
- `seeds/`: los datos base del sistema, iguales en TODOS los ambientes (roles,
  configuración, cuenta Superadministrador, calendario de ejemplo). Con ellos la app
  arranca y se puede ingresar a configurar lo demás.
Se aplican en orden (primero migraciones, luego seeds) y cada archivo queda
registrado en `tbl_migration` (los seeds como `seeds/<archivo>`).

Uso (desde la raíz del proyecto):
    uv run --no-project --env-file .env -- python -m app.migrate            # aplica lo pendiente (migraciones + seeds)
    uv run --no-project --env-file .env -- python -m app.migrate --status   # aplicado / pendiente
    uv run --no-project --env-file .env -- python -m app.migrate --bundle [archivo.sql] [--desde 2026...sql]
        # un solo .sql con lo pendiente + su registro en tbl_migration, para
        # adjuntarlo a la solicitud de despliegue (Base de Datos lo ejecuta)

Al arrancar la app (`startup()`): en desarrollo aplica lo pendiente; en QA/PRO
solo lo reporta (log y /health), porque allí lo aplica Base de Datos antes del
despliegue y el usuario de la app no tiene permiso de ALTER.
"""
import argparse
import hashlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from sqlalchemy.engine import make_url

from .config import settings

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migraciones"
SEEDS_DIR = Path(__file__).resolve().parent.parent / "seeds"
CONTROL_FILE = "20261126_create_esquema_inicial.sql"   # incluye tbl_migration (idempotente)
DEV_ENVS = ("development", "dev", "local")

# Estado del último chequeo (se expone en /health).
STATE: Dict[str, object] = {"pending": [], "changed": [], "error": ""}


def _now_co() -> datetime:
    return datetime.now(timezone(timedelta(hours=-5))).replace(tzinfo=None)


def files() -> List[Path]:
    """Primero la estructura (migraciones/), luego los datos base (seeds/)."""
    return sorted(MIGRATIONS_DIR.glob("*.sql")) + sorted(SEEDS_DIR.glob("*.sql"))


def nombre(path: Path) -> str:
    """Nombre con que se registra en tbl_migration."""
    return f"seeds/{path.name}" if path.parent == SEEDS_DIR else path.name


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_mysql() -> bool:
    return "mysql" in make_url(settings.resolved_database_url).drivername


def _connect():
    """Conexión directa de un solo uso (admite varias sentencias por archivo)."""
    import pymysql
    from pymysql.constants import CLIENT
    url = make_url(settings.resolved_database_url)
    return pymysql.connect(host=url.host, port=url.port or 3306, user=url.username,
                           password=url.password or "", database=url.database,
                           charset="utf8mb4", autocommit=True,
                           client_flag=CLIENT.MULTI_STATEMENTS)


def _run_script(conn, sql: str) -> None:
    with conn.cursor() as cur:
        cur.execute(sql)
        while cur.nextset():
            pass


def applied(conn) -> Dict[str, str]:
    """{archivo: checksum} de lo ya aplicado. Sin tabla de control = nada aplicado
    (no la crea: así --status funciona con un usuario de solo lectura)."""
    import pymysql
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT mig_file, mig_checksum FROM tbl_migration ORDER BY mig_file LIMIT 1000")
            return {f: c for f, c in cur.fetchall()}
    except pymysql.err.ProgrammingError:
        return {}


def status(conn) -> Dict[str, list]:
    done = applied(conn)
    pending = [nombre(p) for p in files() if nombre(p) not in done]
    changed = [nombre(p) for p in files() if nombre(p) in done and done[nombre(p)] != checksum(p)]
    return {"applied": sorted(done), "pending": pending, "changed": changed}


# --------------------------------------------------------------------------- #
# SQLite (solo pruebas): las tablas las crea create_all; aquí se cargan los datos
# base de las migraciones (insert_*), traduciendo el SQL de MySQL a SQLite.
# --------------------------------------------------------------------------- #
def _to_sqlite(sql: str) -> str:
    sql = sql.replace("INSERT IGNORE", "INSERT OR IGNORE").replace("NOW()", "CURRENT_TIMESTAMP")
    return sql.replace(" FROM DUAL", "").replace("\\\\", "\\")


def apply_data_sqlite(engine) -> None:
    """Carga en SQLite los datos base (settings y sugerencias) desde migraciones/.
    executescript interpreta las sentencias (respeta ';' dentro de los textos)."""
    raw = engine.raw_connection()
    try:
        for path in files():
            # El calendario de ejemplo usa funciones de fecha de MySQL: no va en SQLite.
            if "_insert_" in path.name and "eventos_demo" not in path.name:
                raw.driver_connection.executescript(_to_sqlite(path.read_text(encoding="utf-8")))
        raw.commit()
    finally:
        raw.close()


def apply_pending(conn, verbose: bool = True) -> List[str]:
    """Aplica en orden lo pendiente y lo registra. Se detiene en el primer error."""
    _run_script(conn, (MIGRATIONS_DIR / CONTROL_FILE).read_text(encoding="utf-8"))
    done = applied(conn)
    ran = []
    for path in files():
        if nombre(path) in done:
            continue
        _run_script(conn, path.read_text(encoding="utf-8"))
        with conn.cursor() as cur:
            cur.execute("INSERT INTO tbl_migration (mig_file, mig_checksum, mig_applied_at, mig_applied_by) "
                        "VALUES (%s, %s, %s, CURRENT_USER())", (nombre(path), checksum(path), _now_co()))
        ran.append(nombre(path))
        if verbose:
            print(f"[migraciones] aplicada {nombre(path)}")
    return ran


def bundle(pending: List[str]) -> str:
    """Un solo script con lo pendiente y su registro en tbl_migration."""
    out = [
        "-- ============================================================================",
        "-- Intranet XM ISA (PULSE) · Paquete de migraciones para despliegue",
        f"-- Generado: {_now_co():%Y-%m-%d %H:%M} · {len(pending)} migración(es)",
        "-- Motor: MySQL 8. Ejecutar completo, ANTES del despliegue del código (BD -> Cloud).",
        "-- Cada bloque es idempotente y queda registrado en tbl_migration.",
        "-- ============================================================================",
        "",
    ]
    if CONTROL_FILE not in pending:          # la tabla de control ya viene si va el esquema completo
        out += [f"-- >>> {CONTROL_FILE} (tabla de control)",
                (MIGRATIONS_DIR / CONTROL_FILE).read_text(encoding="utf-8").strip(), ""]
    rutas = {nombre(p): p for p in files()}
    for name in pending:
        path = rutas[name]
        out += [f"-- >>> {name}", path.read_text(encoding="utf-8").strip(),
                "INSERT IGNORE INTO tbl_migration (mig_file, mig_checksum, mig_applied_at, mig_applied_by) "
                f"VALUES ('{name}', '{checksum(path)}', NOW(), CURRENT_USER());", ""]
    out += ["-- Validación", "SELECT mig_file, mig_applied_at FROM tbl_migration ORDER BY mig_file LIMIT 100;", ""]
    return "\n".join(out)


def _app_env(conn) -> str:
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT `value` FROM settings WHERE `key` = 'app_env' LIMIT 1")
            row = cur.fetchone()
        return (row[0] if row and row[0] else "development").strip().lower()
    except Exception:  # noqa: BLE001  (base vacía: aún no hay settings)
        return "development"


def startup() -> None:
    """Al arrancar: en desarrollo aplica lo pendiente; en QA/PRO solo reporta."""
    if not _is_mysql() or not files():
        return
    try:
        conn = _connect()
        try:
            if _app_env(conn) in DEV_ENVS:
                apply_pending(conn)
            st = status(conn)
            STATE.update(pending=st["pending"], changed=st["changed"], error="")
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        STATE["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        print(f"[migraciones] no se pudieron verificar/aplicar: {STATE['error']}")
        return
    if STATE["pending"]:
        print(f"[migraciones] PENDIENTES en esta base ({len(STATE['pending'])}): "
              + ", ".join(STATE["pending"]) + " · aplicarlas con Base de Datos antes de usar la app")
    if STATE["changed"]:
        print("[migraciones] ATENCIÓN: archivos modificados después de aplicarse: "
              + ", ".join(STATE["changed"]))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.migrate",
                                     description="Migraciones de base de datos (carpeta migraciones/).")
    parser.add_argument("--status", action="store_true", help="muestra lo aplicado y lo pendiente")
    parser.add_argument("--bundle", nargs="?", const="-", metavar="ARCHIVO",
                        help="genera un .sql con lo pendiente (sin ARCHIVO, lo imprime)")
    parser.add_argument("--desde", metavar="MIGRACION",
                        help="con --bundle: incluir desde esta migración, sin consultar la base")
    args = parser.parse_args(argv)

    if not _is_mysql():
        print("Las migraciones aplican solo a MySQL; con SQLite las tablas las crea la app al arrancar.")
        return 1

    if args.bundle and args.desde:
        names = [nombre(p) for p in files()]
        if args.desde not in names:
            print(f"No existe la migración {args.desde}")
            return 1
        pending = names[names.index(args.desde):]
    else:
        conn = _connect()
        try:
            st = status(conn)
            if args.status:
                url = make_url(settings.resolved_database_url)
                print(f"Base: {url.database} en {url.host}:{url.port}")
                for name in [nombre(p) for p in files()]:
                    mark = "pendiente" if name in st["pending"] else (
                        "MODIFICADA tras aplicarse" if name in st["changed"] else "aplicada")
                    print(f"  {mark:<26} {name}")
                return 0
            if not args.bundle:
                ran = apply_pending(conn)
                print(f"{len(ran)} archivo(s) aplicado(s)." if ran else "Sin pendientes.")
                return 0
            pending = st["pending"]
        finally:
            conn.close()

    sql = bundle(pending)
    if args.bundle == "-":
        print(sql)
    else:
        Path(args.bundle).write_text(sql, encoding="utf-8")
        print(f"Paquete con {len(pending)} migración(es): {args.bundle}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
