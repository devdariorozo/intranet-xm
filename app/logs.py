"""Registro de eventos de PULSE: un estándar, un archivo plano por día y la salida
estándar (Grafana).

Formato: una línea por evento, campos separados por " | ":

    2026-11-24 07:30:02 -05:00 | ERROR | correo.diario | MAIL-003 | Falló el envío… | Acción: … | ref=7f3a9c

    fecha y hora de Colombia | nivel | módulo | código | qué pasó | acción sugerida | referencia

- Archivo: data/logs/intranet-xm-AAAA-MM-DD.log. A la medianoche (hora de
  Colombia) el siguiente evento abre el archivo del nuevo día. Se conservan los
  días que diga `log_retention_days` (tabla settings).
- Códigos: catálogo CODES (abajo) y docs/Codigos-de-eventos.md, con causa y solución.
- Nunca se registran contraseñas ni llaves; los correos se enmascaran (r***@dominio).
- data/ debe ser un volumen persistente en QA/PRO (si no, los archivos se pierden
  al reiniciar el pod; Grafana sigue recibiendo la salida estándar).
"""
from __future__ import annotations

import re
import sys
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, List, Optional

PROJECT = "intranet-xm"
LOG_DIR = Path("data/logs")
LEVELS = ("DEBUG", "INFO", "WARN", "ERROR", "CRITICAL")
_COLOMBIA = timezone(timedelta(hours=-5))
_SEP = " | "

# código -> (título, acción sugerida). Debe coincidir con docs/Codigos-de-eventos.md.
CODES = {
    # Sistema
    "SYS-001": ("Aplicación iniciada", ""),
    "SYS-002": ("El scheduler no pudo iniciar",
                "Revisar el error en esta línea; sin scheduler no sale el correo diario ni se "
                "sincroniza la configuración. Reiniciar el pod; si persiste, escalar a desarrollo"),
    "SYS-003": ("Falló una tarea programada",
                "Revisar el detalle; la tarea se reintenta en su siguiente ejecución"),
    "SYS-004": ("Configuración inválida o incompleta: la app no arranca",
                "Aplicar las migraciones pendientes (python -m app.migrate --status) o corregir "
                "el valor indicado en la tabla settings"),
    "SYS-500": ("Error no controlado en una petición",
                "Buscar el ref que vio el usuario; reportar a desarrollo con esta línea"),
    # Configuración
    "CFG-001": ("Configuración recargada en caliente", ""),
    "CFG-002": ("Cambio de configuración rechazado por inválido",
                "Corregir el valor indicado en la tabla settings o desde Admin → Configuración"),
    "CFG-003": ("No se pudo leer la configuración (base de datos)",
                "Verificar la conexión a la base; la app conserva la última configuración válida"),
    # Base de datos
    "DB-001": ("Pool de conexiones configurado", ""),
    "DB-002": ("Pool ajustado al tope de 20 conexiones",
               "Revisar db_pool_size + db_max_overflow en settings (máximo 20)"),
    # Acceso
    "AUTH-001": ("Inicio de sesión fallido",
                 "Si se repite para el mismo usuario, verificar si es un intento indebido"),
    "AUTH-004": ("No hay ningún Superadministrador activo",
                 "Asignar el rol por base de datos: UPDATE users SET rol_id = 1 "
                 "WHERE email = '...' (docs/Autenticacion-y-sesion.md)"),
    "AUTH-005": ("Inicio de sesión", ""),
    "AUTH-007": ("Envío doble rechazado (misma acción mientras la anterior seguía en proceso)",
                 "Normal si fue un doble clic; si se repite mucho del mismo usuario, revisar"),
    "AUTH-008": ("Cuenta bloqueada por intentos fallidos de inicio de sesión",
                 "Si no fue el titular, puede ser un intento de adivinar la contraseña: revisar AUTH-001 "
                 "de esa cuenta. Se desbloquea sola al vencer el tiempo o desde Usuarios → Desbloquear"),
    "AUTH-009": ("Cuenta desbloqueada por un administrador", ""),
    "AUTH-010": ("Sesión cerrada por el usuario (Cerrar sesión)", ""),
    "AUTH-011": ("Sesión cerrada por inactividad", "Informativo. El tiempo se ajusta en Configuración → Sesión y seguridad"),
    "AUTH-012": ("Sesión cerrada al cerrar la intranet o el navegador",
                 "Informativo. Se desactiva en Configuración → Sesión y seguridad"),
    "AUTH-013": ("Sesiones cerradas por desactivar, eliminar o cambiar la contraseña del usuario", ""),
    "AUTH-006": ("Petición rechazada por protección CSRF",
                 "Si es un usuario real, que recargue la página; si se repite desde otro sitio, puede ser un intento de ataque"),
    "AUTH-003": ("Acceso denegado por rol o permiso",
                 "Si no es un error de navegación, revisar quién intentó y por qué; los permisos "
                 "se ajustan en Administración → Roles y permisos"),
    "AUTH-002": ("No hay ningún administrador activo",
                 "Crear o reactivar un admin por base de datos (docs/Autenticacion-y-sesion.md)"),
    # Roles y permisos
    "ROL-001": ("Permisos de un rol actualizados", ""),
    "ROL-002": ("Rol creado", ""),
    "ROL-003": ("Rol eliminado", ""),
    "ROL-004": ("Un usuario se bajó a sí mismo de rol", ""),
    # Usuarios
    "USR-001": ("Usuario eliminado", ""),
    "USR-002": ("Usuario restaurado", ""),
    "USR-003": ("Contraseña asignada por un administrador", ""),
    "USR-005": ("Importación de usuarios rechazada (archivo inválido)", "Revisar el formato: .csv UTF-8 o .xlsx con email, full_name, role, operative_role, password"),
    "USR-004": ("Acceso de un usuario activado o desactivado", ""),
    "USR-006": ("Carga masiva de usuarios (creados y filas rechazadas)", ""),
    "USR-007": ("Correo de un usuario cambiado por un administrador", ""),
    # Correo
    "MAIL-001": ("Correo enviado", ""),
    "MAIL-002": ("Correo guardado como mockup (SMTP sin configurar)",
                 "Configurar usuario y contraseña en Admin → Configuración → Correo (SMTP)"),
    "MAIL-003": ("Falló el envío de correo",
                 "Revisar servidor, usuario y contraseña de aplicación en Admin → Configuración "
                 "→ Correo; ver detalle en mail_log"),
    "MAIL-010": ("Correo diario pausado", ""),
    "MAIL-013": ("Correo diario: hoy no hay eventos en el calendario", ""),
    "MAIL-014": ("Correo diario enviado a mano (botón Enviar correo diario)", ""),
    "MAIL-017": ("Prueba de conexión SMTP correcta", ""),
    "MAIL-018": ("Prueba de conexión SMTP fallida", "Revisar servidor, puerto, seguridad, usuario y contraseña en Configuración → Correo"),
    "MAIL-019": ("Correo diario reprogramado (cambió la hora configurada)", ""),
    "MAIL-016": ("Mailing repetido rechazado (mismo envío antes del tiempo configurado)", "Normal si se pulsó Enviar varias veces"),
    "MAIL-015": ("Correo diario ya enviado hoy por otra instancia (no se repite)", ""),
    "MAIL-011": ("Correo diario sin destinatarios configurados",
                 "Elegir los destinatarios en Configuración → Correo diario"),
    "MAIL-012": ("Destinatarios del correo diario inactivos",
                 "Revisar los destinatarios en Configuración → Correo diario"),
    # IA
    "IA-001": ("Error del proveedor de IA (chat o carga de eventos)",
               "Revisar llave, modelo y saldo en Configuración → Inteligencia artificial; 401/403 = llave inválida, "
               "429 = sin saldo, cuota o límite, 5xx = caída del proveedor. Se avisa en la campana"),
    "IA-004": ("Respuesta del asistente cortada por longitud",
               "El modelo agotó el cupo de salida (incluye su razonamiento interno). Si se repite, "
               "revisar MAX_TOKENS_RESPUESTA en app/services/ai.py"),
    "IA-005": ("Usuario bloqueado por su tope mensual de tokens",
               "Si necesita más, subir el tope en Configuración → Inteligencia artificial; se renueva el día 1"),
    "IA-002": ("Falló el cálculo de embeddings (búsqueda por palabras)",
               "403 = la llave no tiene permiso del modelo de embeddings: habilitarlo en la "
               "cuenta de OpenAI; luego Reindexar todos en Admin → Base de conocimiento"),
    "IA-003": ("Falló el modelo local de embeddings (solo desarrollo)",
               "Verificar que sentence-transformers esté instalado"),
    # Base de conocimiento
    "KB-002": ("Documento eliminado", ""),
    "KB-003": ("Documentos restaurados", ""),
    "CAL-001": ("Hitos del calendario eliminados", ""),
    "CAL-002": ("Hitos del calendario restaurados", ""),
    "CAL-003": ("Enlace público del calendario activado", "Quien tenga el enlace ve el calendario sin iniciar sesión"),
    "CAL-004": ("Enlace público del calendario desactivado", ""),
    "CAL-005": ("Enlace público del calendario regenerado", "El enlace anterior dejó de funcionar: compartir el nuevo"),
    "KB-001": ("Documento indexado sin embeddings",
               "Cuando OpenAI responda, usar Reindexar en Admin → Base de conocimiento"),
}

_EMAIL = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_lock = threading.Lock()
_state = {"day": None, "fh": None}


def mask(text: str) -> str:
    """Enmascara correos (r.rozo@x.com → r***@x.com)."""
    return _EMAIL.sub(r"\1***@\2", text)


def _clean(text: str) -> str:
    """Una línea por evento: sin saltos de línea ni el separador de campos."""
    text = str(text).replace("\r", " ").replace("\n", " ⏎ ").replace("|", "/")
    return mask(" ".join(text.split()))


def _now() -> datetime:
    return datetime.now(_COLOMBIA)


def file_for(day: date) -> Path:
    return LOG_DIR / f"{PROJECT}-{day.isoformat()}.log"


def _retention_days() -> Optional[int]:
    try:
        from . import appsettings
        return int(appsettings.get("log_retention_days")) if appsettings.loaded() else None
    except Exception:  # noqa: BLE001
        return None


def _purge(today: date) -> None:
    days = _retention_days()
    if not days:
        return
    limit = today - timedelta(days=days)
    for f in LOG_DIR.glob(f"{PROJECT}-*.log"):
        try:
            if date.fromisoformat(f.stem[len(PROJECT) + 1:]) < limit:
                f.unlink()
        except (ValueError, OSError):
            continue


def _write_file(line: str, day: date) -> None:
    with _lock:
        if _state["day"] != day:
            if _state["fh"]:
                _state["fh"].close()
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            _state["fh"] = open(file_for(day), "a", encoding="utf-8")
            _state["day"] = day
            _purge(day)
        _state["fh"].write(line + "\n")
        _state["fh"].flush()


def event(level: str, module: str, code: str, message: str,
          action: Optional[str] = None, ref: Optional[str] = None) -> str:
    """Registra un evento y devuelve su ref (para mostrarlo al usuario si aplica).
    Nunca lanza excepción: un fallo al escribir el archivo no debe tumbar la app."""
    level = level if level in LEVELS else "INFO"
    ref = ref or uuid.uuid4().hex[:6]
    if action is None:
        action = CODES.get(code, ("", ""))[1]
    stamp = _now()
    fields = [stamp.strftime("%Y-%m-%d %H:%M:%S -05:00"), level, _clean(module), code,
              _clean(message), "Acción: " + _clean(action) if action else "-", f"ref={ref}"]
    line = _SEP.join(fields)
    print(line, file=sys.stdout, flush=True)          # Grafana (salida estándar)
    try:
        _write_file(line, stamp.date())
    except Exception as exc:  # noqa: BLE001
        print(f"[logs] no se pudo escribir el archivo de log ({type(exc).__name__})",
              file=sys.stderr, flush=True)
    return ref


def info(module, code, message, action=None):
    return event("INFO", module, code, message, action)


def warn(module, code, message, action=None):
    return event("WARN", module, code, message, action)


def error(module, code, message, action=None):
    return event("ERROR", module, code, message, action)


def critical(module, code, message, action=None):
    return event("CRITICAL", module, code, message, action)


# --------------------------------------------------------------------------- #
# Lectura (vista Admin → Logs)
# --------------------------------------------------------------------------- #
def parse(line: str) -> Optional[dict]:
    parts = line.rstrip("\n").split(_SEP)
    if len(parts) != 7:
        return None
    ts, level, module, code, message, action, ref = parts
    return {"ts": ts, "level": level, "module": module, "code": code, "message": message,
            "action": "" if action == "-" else action.removeprefix("Acción: "), "ref": ref.removeprefix("ref=")}


def available_days() -> List[date]:
    """Días con archivo, del más reciente al más antiguo."""
    days = []
    for f in LOG_DIR.glob(f"{PROJECT}-*.log"):
        try:
            days.append(date.fromisoformat(f.stem[len(PROJECT) + 1:]))
        except ValueError:
            continue
    return sorted(days, reverse=True)


def read(day: date, levels: Optional[set] = None, text: str = "",
         limit: int = 500) -> Iterator[dict]:
    """Eventos de un día, del más reciente al más antiguo, con filtros."""
    path = file_for(day)
    if not path.exists():
        return
    text = text.strip().lower()
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    n = 0
    for line in reversed(lines):
        row = parse(line)
        if row is None:
            continue
        if levels and row["level"] not in levels:
            continue
        if text and text not in line.lower():
            continue
        yield row
        n += 1
        if n >= limit:
            return


def level_counts(day: date) -> dict:
    """Cuántos eventos de cada nivel tiene el archivo del día."""
    counts = {lv: 0 for lv in LEVELS}
    path = file_for(day)
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            row = parse(line)
            if row and row["level"] in counts:
                counts[row["level"]] += 1
    return counts


def resumen(day: date, levels: Optional[set] = None, text: str = "", top: int = 6) -> dict:
    """Indicadores del día SEGÚN LOS FILTROS (niveles y texto): total, por nivel,
    por hora (0-23), códigos y módulos más frecuentes y el último error."""
    path = file_for(day)
    out = {"total": 0, "por_nivel": {lv: 0 for lv in LEVELS}, "por_hora": [0] * 24,
           "codigos": [], "modulos": [], "ultimo_error": None}
    if not path.exists():
        return out
    text = text.strip().lower()
    codigos: dict = {}
    modulos: dict = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        row = parse(line)
        if row is None or (levels and row["level"] not in levels) or (text and text not in line.lower()):
            continue
        out["total"] += 1
        out["por_nivel"][row["level"]] = out["por_nivel"].get(row["level"], 0) + 1
        try:
            out["por_hora"][int(row["ts"][11:13])] += 1
        except (ValueError, IndexError):
            pass
        codigos[row["code"]] = codigos.get(row["code"], 0) + 1
        modulos[row["module"]] = modulos.get(row["module"], 0) + 1
        if row["level"] in ("ERROR", "CRITICAL"):
            out["ultimo_error"] = row                    # el archivo va en orden: queda el más reciente
    orden = lambda d: sorted(d.items(), key=lambda kv: kv[1], reverse=True)[:top]
    out["codigos"] = [{"code": c, "n": n, "titulo": CODES.get(c, ("", ""))[0],
                       "accion": CODES.get(c, ("", ""))[1]} for c, n in orden(codigos)]
    out["modulos"] = [{"nombre": m, "n": n} for m, n in orden(modulos)]
    return out


def eventos(code: str, dias: int = 14) -> List[dict]:
    """Eventos de un código en los últimos `dias` días (archivos diarios), con su
    fecha. Ej.: inicios de sesión (AUTH-005) para el Panel."""
    hoy = _now().date()
    out = []
    for i in range(dias):
        d = hoy - timedelta(days=i)
        path = file_for(d)
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if f"{_SEP}{code}{_SEP}" not in line:
                continue
            row = parse(line)
            if row:
                row["dia"] = d
                out.append(row)
    return out
