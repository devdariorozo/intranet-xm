"""Configuración en tiempo de ejecución, respaldada en la tabla `settings` (MySQL).

Única fuente de verdad: la tabla `settings`. Sus claves, valores iniciales y
descripciones se crean con las migraciones (`migraciones/*_insert_settings_base.sql`);
aquí NO hay valores por defecto. Este módulo solo conoce el CATÁLOGO: qué claves
necesita la app y de qué tipo es cada una, para validarlas.

- Al arrancar, `load()` lee la tabla, valida el catálogo completo y, si falta una
  clave o un valor es inválido, la app NO arranca y lo dice (política de
  configuración dinámica: fallar de forma explícita sin configuración válida).
- Las lecturas (`get`) salen de un snapshot en memoria, nunca de la base.
- `sync()` (cada 30 s, scheduler) recarga en caliente si la tabla cambió; si el
  contenido nuevo es inválido, conserva el snapshot anterior y lo reporta.
- Solo la CONEXIÓN a la base vive en el `.env` (ver `config.py`).
"""
import hashlib
from typing import Callable, Dict, List, Tuple

from sqlmodel import Session, select

from .models import Setting

from . import logs


class ConfigError(RuntimeError):
    """Configuración ausente o inválida en la tabla `settings`."""


# ---------------------------------------------------------------------------
# Catálogo: clave -> validador. Valores y descripciones viven en la base.
# ---------------------------------------------------------------------------
_BOOL_WORDS = ("true", "false", "1", "0", "yes", "no", "on", "off", "si", "sí")


def _text(v: str) -> bool:
    return True


def _required(v: str) -> bool:
    return bool(v.strip())


def _bool(v: str) -> bool:
    return v.strip().lower() in _BOOL_WORDS


def _int_range(lo: int, hi: int) -> Callable[[str], bool]:
    def check(v: str) -> bool:
        try:
            return lo <= int(float(v)) <= hi
        except (TypeError, ValueError):
            return False
    return check


def _float_min(lo: float) -> Callable[[str], bool]:
    def check(v: str) -> bool:
        try:
            return float(v) >= lo
        except (TypeError, ValueError):
            return False
    return check


def _id_list(v: str) -> bool:
    """Vacío o ids enteros positivos separados por coma (ej. "3,9,10")."""
    parts = [x.strip() for x in v.split(",") if x.strip()]
    return all(x.isdigit() and int(x) > 0 for x in parts)


# Lo que la app sabe leer (capacidad del extractor de texto, no configuración):
# el asistente y la base de conocimiento solo pueden admitir estos tipos.
LEIBLES = (".pdf", ".docx", ".doc", ".txt", ".md")


def _extensiones(permitidas: Tuple[str, ...] = ()) -> Callable[[str], bool]:
    """Extensiones separadas por coma (".pdf,.docx"); al menos una. Con
    `permitidas`, solo se aceptan esas."""
    import re as _re

    def check(v: str) -> bool:
        exts = [x.strip().lower() for x in (v or "").split(",") if x.strip()]
        return bool(exts) and all(_re.fullmatch(r"\.[a-z0-9]{1,8}", x) and (not permitidas or x in permitidas)
                                  for x in exts)
    return check


def _hora(v: str) -> bool:
    """HH:MM en 24 horas (00:00 a 23:59)."""
    import re as _re
    m = _re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", (v or "").strip())
    return bool(m)


def hora_diaria() -> tuple:
    """(hora, minuto) del correo diario automático (setting mailing_daily_hora)."""
    h, m = (get("mailing_daily_hora") or "07:30").split(":")
    return int(h), int(m)


def _one_of(*options: str) -> Callable[[str], bool]:
    return lambda v: v.strip().lower() in options


DEV_ENVS = ("development", "dev", "local")

CATALOG: Dict[str, Tuple[Callable[[str], bool], str]] = {
    # Aplicación
    "app_name": (_required, "texto no vacío"),
    "app_env": (_one_of(*DEV_ENVS, "production", "qa", "quality"), "development (Local) | qa (Calidad) | production (Producción)"),
    "base_url": (_text, "texto"),
    "secret_key": (_required, "texto no vacío (lo genera la app)"),
    # Proveedor de IA
    "ai_api_key": (_text, "texto (vacío = sin IA)"),
    "ai_base_url": (_text, "texto (vacío = OpenAI)"),
    "ai_model": (_required, "texto no vacío"),
    "ai_embedding_model": (_required, "texto no vacío"),
    "ai_monthly_token_limit": (_int_range(0, 10**12), "entero >= 0"),
    "ai_price_per_1m_usd": (_float_min(0), "número >= 0"),
    "ai_usd_to_cop": (_float_min(0), "número >= 0"),
    "ai_monthly_cost_alert_cop": (_float_min(0), "número >= 0"),
    "chat_system_prompt": (_required, "texto no vacío"),
    # Correo (SMTP)
    "smtp_provider": (_required, "auto | custom | gmail | titan | ..."),
    "smtp_host": (_text, "texto"),
    "smtp_port": (_int_range(1, 65535), "entero 1-65535"),
    "smtp_user": (_text, "texto (vacío = no se envía)"),
    "smtp_password": (_text, "texto (vacío = no se envía)"),
    "smtp_from": (_text, "texto"),
    "smtp_security": (_one_of("starttls", "ssl", "plain"), "starttls | ssl | plain"),
    "smtp_from_name": (_text, "texto"),
    "smtp_reply_to": (_text, "correo o vacío"),
    # Mailing del calendario
    "mailing_subject": (_required, "texto no vacío"),
    "mailing_daily_enabled": (_bool, "true | false"),
    "mailing_daily_recipients": (_id_list, "ids de usuario separados por coma (vacío = nadie)"),
    "mailing_daily_hora": (_hora, "HH:MM en 24 horas (ej. 07:30)"),
    # Archivos adjuntos (Configuración → Archivos adjuntos)
    "asistente_adjunto_tipos": (_extensiones(LEIBLES), "extensiones legibles separadas por coma (.pdf,.docx,.doc,.txt,.md)"),
    "asistente_adjunto_max_mb": (_int_range(1, 50), "entero 1-50"),
    "mailing_adjuntos_tipos": (_extensiones(), "extensiones separadas por coma (ej. .pdf,.docx,.xlsx)"),
    "mailing_adjuntos_max_archivos": (_int_range(0, 20), "entero 0-20 (0 = sin anexos)"),
    "mailing_adjuntos_max_mb": (_int_range(1, 25), "entero 1-25"),
    "mailing_adjuntos_total_mb": (_int_range(1, 25), "entero 1-25"),
    "kb_archivo_tipos": (_extensiones(LEIBLES), "extensiones legibles separadas por coma (.pdf,.docx,.doc,.txt,.md)"),
    "kb_archivo_max_mb": (_int_range(1, 100), "entero 1-100"),
    # Bloqueo de inicio de sesión (Configuración → Aplicación)
    "login_intentos_max": (_int_range(3, 20), "entero 3-20"),
    "login_bloqueo_minutos": (_int_range(1, 1440), "entero 1-1440"),
    # Cierre de sesión (app/sesiones.py)
    "sesion_inactividad_minutos": (_int_range(5, 720), "entero 5-720"),
    "sesion_cerrar_con_navegador": (_bool, "true | false"),
    # Enlace público del calendario (pages.calendario_publico)
    "calendario_publico_activo": (_bool, "true | false"),
    "calendario_publico_clave": (_text, "texto (lo genera la app)"),
    # Límites de uso (Configuración → Límites de uso)
    "asistente_max_caracteres": (_int_range(200, 50000), "entero 200-50000"),
    "riesgo_min_palabras": (_int_range(1, 50), "entero 1-50"),
    "riesgo_max_caracteres": (_int_range(100, 20000), "entero 100-20000"),
    "usuarios_import_max_kb": (_int_range(10, 20480), "entero 10-20480 (KB)"),
    "usuarios_import_max_filas": (_int_range(1, 50000), "entero 1-50000"),
    "mailing_repetir_segundos": (_int_range(0, 3600), "entero 0-3600 (0 = sin bloqueo)"),
    # Pool de conexiones (se leen al arrancar; tope total 20)
    "db_pool_size": (_int_range(1, 20), "entero 1-20"),
    # Registro de eventos (app/logs.py)
    "log_retention_days": (_int_range(1, 365), "entero 1-365"),
    "db_max_overflow": (_int_range(0, 19), "entero 0-19"),
    "db_pool_timeout": (_int_range(1, 3600), "entero 1-3600"),
    "db_pool_recycle": (_int_range(60, 86400), "entero 60-86400"),
    "db_pool_pre_ping": (_bool, "true | false"),
}

_cache: Dict[str, str] = {}
# Versión del snapshot vigente (huella del contenido) y fecha de carga: /health.
VERSION: dict = {"hash": "", "loaded_at": "", "errors": 0, "last_error": ""}


def validate(data: Dict[str, str]) -> List[str]:
    """Lista de problemas del catálogo frente a `data` (vacía = válido)."""
    problems = []
    for key, (check, expected) in CATALOG.items():
        if key not in data or data[key] is None:
            problems.append(f"{key}: falta")
        elif not check(str(data[key])):
            problems.append(f"{key}: valor inválido (se espera {expected})")
    return problems


def _fingerprint(rows) -> str:
    h = hashlib.sha256()
    for key, value in sorted(rows, key=lambda r: r[0]):
        h.update(f"{key}\x1f{value}\x1e".encode("utf-8"))
    return h.hexdigest()[:12]


def _read(session: Session) -> List[Tuple[str, str]]:
    return list(session.exec(select(Setting.key, Setting.value)).all())


def _apply(rows) -> None:
    """Reemplaza el snapshot completo de una sola vez (sin mezclar versiones)."""
    global _cache
    from .models import now
    _cache = {k: (v if v is not None else "") for k, v in rows}
    VERSION.update(hash=_fingerprint(rows), loaded_at=now().isoformat(timespec="seconds"))


def load(session: Session) -> dict:
    """Carga y valida la configuración. Si es inválida, lanza ConfigError con el
    detalle (al arrancar, la app no levanta: se corrige aplicando migraciones o
    desde la base)."""
    rows = _read(session)
    problems = validate(dict(rows))
    if problems:
        raise ConfigError("Configuración inválida en la tabla settings "
                          "(¿faltan migraciones? python -m app.migrate --status):\n  - "
                          + "\n  - ".join(problems))
    _apply(rows)
    return dict(_cache)


def sync(session: Session) -> bool:
    """Recarga en caliente si cambió el contenido de `settings`. Si la base no
    responde o el contenido nuevo es inválido, conserva el snapshot vigente,
    suma un error y lo reporta. Devuelve True si recargó."""
    try:
        rows = _read(session)
    except Exception as exc:  # noqa: BLE001
        VERSION["errors"] += 1
        VERSION["last_error"] = f"lectura: {type(exc).__name__}"
        logs.error("config.sync", "CFG-003",
                   f"Sincronización fallida, se conserva la versión {VERSION['hash']} "
                   f"({type(exc).__name__})")
        return False
    if _fingerprint(rows) == VERSION["hash"]:
        return False
    problems = validate(dict(rows))
    if problems:
        VERSION["errors"] += 1
        VERSION["last_error"] = "; ".join(problems)[:300]
        logs.error("config.sync", "CFG-002",
                   f"Cambio rechazado, se conserva la versión {VERSION['hash']}: "
                   + "; ".join(problems))
        return False
    old = VERSION["hash"]
    antes = dict(_cache)
    _apply(rows)
    # Auditoría: cambios hechos fuera de la pantalla (SQL directo u otra instancia).
    try:
        from . import auditoria
        if auditoria.registrar_externos(session, antes, dict(_cache)):
            session.commit()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        logs.error("config.sync", "CFG-003", f"No se pudo registrar la auditoría: {type(exc).__name__}")
    VERSION["last_error"] = ""
    logs.info("config.sync", "CFG-001", f"Configuración recargada en caliente: {old} -> {VERSION['hash']}")
    return True


def loaded() -> bool:
    return bool(_cache)


def all_settings() -> dict:
    """Copia del snapshot actual (para el panel de configuración)."""
    return dict(_cache)


def get(key: str) -> str:
    """Valor de una clave del catálogo desde el snapshot en memoria."""
    if key not in CATALOG:
        raise KeyError(f"'{key}' no está en el catálogo de configuración (app/appsettings.py)")
    if not _cache:
        raise ConfigError("La configuración aún no está cargada (appsettings.load)")
    return _cache.get(key, "")


def get_bool(key: str) -> bool:
    return get(key).strip().lower() in ("1", "true", "yes", "on", "si", "sí")


def get_int(key: str) -> int:
    return int(float(get(key).strip()))


def get_exts(key: str) -> List[str]:
    """Extensiones configuradas en `key`, en minúscula (".pdf", ".docx", ...)."""
    return [x.strip().lower() for x in get(key).split(",") if x.strip()]


def get_ids(key: str) -> List[int]:
    """Lista de ids de una clave tipo "3,9,10" (vacía si no hay)."""
    return [int(x) for x in get(key).split(",") if x.strip()]


def get_float(key: str) -> float:
    return float(get(key).strip())


def is_dev() -> bool:
    return get("app_env").strip().lower() in DEV_ENVS


def ai_enabled() -> bool:
    return bool(get("ai_api_key").strip())


def smtp_enabled() -> bool:
    """True si hay usuario y se puede deducir un servidor (proveedor, dominio o host)."""
    if not get("smtp_user").strip():
        return False
    provider = get("smtp_provider").strip().lower()
    if provider == "custom":
        return bool(get("smtp_host").strip())
    if provider != "auto":
        return True  # proveedor predefinido (gmail, titan, zoho, ...)
    from .services.smtp_providers import detect_provider
    return bool(get("smtp_host").strip() or detect_provider(get("smtp_user")))
