"""Carga masiva de usuarios desde CSV o XLSX.

Normaliza los encabezados (admite espacios antes/después y mayúsculas) y mapea
los roles del cliente ("Colaborador", "Facilitador Metodológico",
"Gestor de Proyecto", …) a los valores internos del sistema.
"""
import csv
import io
import re
import secrets
import time
from typing import Dict, List, Optional, Tuple

from sqlmodel import Session, select

from ..models import Role, OperativeRole, User
from ..auth import hash_password, validate_password


def normalize_role(value) -> int:
    """Id de rol (tbl_rol) a partir de lo que llegue: el id, el nombre del rol
    (como se ve en Roles y permisos) o un sinónimo de los roles base. Lo que no se
    reconoce queda como Colaborador. Si el actor puede asignarlo lo decide la regla
    de rangos (auth.puede_asignar_rol), no esta función."""
    from .. import permisos
    v = str(value if value is not None else "").strip().lower()
    if v.isdigit() and int(v) in permisos.roles():
        return int(v)
    if v in ("superadmin", "superadministrador"):
        return int(Role.superadmin)   # se reconoce para que la regla de rangos lo rechace
    if v in ("admin", "administrador", "administrator"):
        return int(Role.admin)
    for rid, r in permisos.roles().items():
        if v == r["nombre"].strip().lower():
            return rid
    return int(Role.colaborador)


def resolver_rol(value) -> Optional[int]:
    """Como normalize_role, pero estricto: None si el rol no existe (la carga
    masiva rechaza la fila en lugar de asignar Colaborador por defecto)."""
    from .. import permisos
    v = str(value if value is not None else "").strip().lower()
    if not v:
        return None
    if v.isdigit():
        return int(v) if int(v) in permisos.roles() else None
    if v in ("superadmin", "superadministrador"):
        return int(Role.superadmin)
    if v in ("admin", "administrador", "administrator"):
        return int(Role.admin)
    for rid, r in permisos.roles().items():
        if v == r["nombre"].strip().lower():
            return rid
    return None


def resolver_orole(value) -> Optional[OperativeRole]:
    """Rol operativo estricto: facilitador, gestor, ambos o los nombres del cliente
    (Facilitador Metodológico, Gestor de Proyecto). None si no se reconoce."""
    v = str(value or "").strip().lower()
    if not v:
        return None
    if v in {r.value for r in OperativeRole}:
        return OperativeRole(v)
    if v.startswith("facilitador"):
        return OperativeRole.facilitador
    if v.startswith("gestor"):
        return OperativeRole.gestor
    return None


CORREO_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_orole(value: str) -> OperativeRole:
    v = (value or "").strip().lower()
    if "facilitad" in v:
        return OperativeRole.facilitador
    if "gestor" in v or "gesti" in v:
        return OperativeRole.gestor
    if "ambos" in v:
        return OperativeRole.ambos
    if v in {r.value for r in OperativeRole}:
        return OperativeRole(v)
    return OperativeRole.gestor


Row = Tuple[str, str, str, str, str]  # email, full_name, role, operative_role, password

# Validación del archivo ANTES de importar: solo CSV o XLSX reales, de tamaño y
# filas acotados y con las columnas esperadas. Si algo falla no se crea nada.
def limites() -> tuple:
    """(bytes, filas) máximos de importación: settings (Configuración → Límites de uso)."""
    from .. import appsettings
    return appsettings.get_int("usuarios_import_max_kb") * 1024, appsettings.get_int("usuarios_import_max_filas")
EXTENSIONES = (".csv", ".xlsx")
# columna -> nombres aceptados en el encabezado (sin mayúsculas ni espacios extra)
COLUMNAS = {
    "email": ("email", "correo"),
    "full_name": ("full_name", "nombre"),
    "role": ("role", "rol"),
    "operative_role": ("operative_role", "rol_operativo"),
    "password": ("password", "contrasena", "contraseña"),
}


class ArchivoInvalido(ValueError):
    """El archivo no cumple las condiciones de la importación."""


def _encabezado(cols: List[str]) -> None:
    norm = {str(c or "").strip().lower() for c in cols}
    faltan = [k for k, alias in COLUMNAS.items() if not norm & set(alias)]
    if faltan:
        raise ArchivoInvalido("Al archivo le faltan columnas: " + ", ".join(faltan)
                              + ". Debe tener: email, full_name, role, operative_role, password.")


def validar_y_leer(filename: str, raw: bytes) -> List[Row]:
    """Valida el archivo y devuelve sus filas, o lanza ArchivoInvalido con el motivo."""
    return [r for _, r in validar_y_leer_numerado(filename, raw)]


def validar_y_leer_numerado(filename: str, raw: bytes) -> List[Tuple[int, Row]]:
    """Como validar_y_leer, con el número de fila del archivo de cada registro."""
    name = (filename or "").lower().strip()
    if not name.endswith(EXTENSIONES):
        raise ArchivoInvalido("Solo se aceptan archivos .csv o .xlsx.")
    if not raw:
        raise ArchivoInvalido("El archivo está vacío.")
    MAX_BYTES, MAX_FILAS = limites()
    if len(raw) > MAX_BYTES:
        raise ArchivoInvalido(f"El archivo supera {MAX_BYTES // 1024} KB. Divídelo en partes de hasta {MAX_FILAS} usuarios.")
    if name.endswith(".xlsx"):
        if not raw.startswith(b"PK\x03\x04"):            # un .xlsx real es un ZIP
            raise ArchivoInvalido("El archivo no es un Excel (.xlsx) válido.")
        try:
            import openpyxl
            ws = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True).active
            header = next(ws.iter_rows(values_only=True), None) or []
        except Exception:  # noqa: BLE001
            raise ArchivoInvalido("No se pudo leer el Excel: verifica que no esté dañado ni protegido.")
        _encabezado(list(header))
        rows = _read_xlsx(raw)
    else:
        if b"\x00" in raw[:4096]:
            raise ArchivoInvalido("El archivo no es un CSV de texto.")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ArchivoInvalido("El CSV debe estar guardado en UTF-8 (en Excel: “CSV UTF-8”).")
        header = next(csv.reader(io.StringIO(text)), [])
        _encabezado(header)
        rows = _read_csv(raw)
    # Número de fila del archivo (la 1 es el encabezado): sirve para el reporte de rechazados.
    rows = [(i + 2, r) for i, r in enumerate(rows) if any((c or "").strip() for c in r)]
    if not rows:
        raise ArchivoInvalido("El archivo no tiene filas con datos.")
    if len(rows) > MAX_FILAS:
        raise ArchivoInvalido(f"El archivo tiene {len(rows)} filas; el máximo es {MAX_FILAS}.")
    return rows


def read_user_rows(filename: str, raw: bytes) -> List[Row]:
    """Convierte un CSV o XLSX en una lista de filas normalizadas."""
    name = (filename or "").lower()
    if name.endswith(".xlsx") or name.endswith(".xlsm"):
        return _read_xlsx(raw)
    return _read_csv(raw)


def _read_csv(raw: bytes) -> List[Row]:
    text = raw.decode("utf-8-sig", errors="ignore")
    reader = csv.DictReader(io.StringIO(text))
    rows: List[Row] = []
    for row in reader:
        norm = {str(k).strip().lower(): v for k, v in (row or {}).items() if k is not None}
        rows.append((
            (norm.get("email") or "").strip(),
            (norm.get("full_name") or norm.get("nombre") or "").strip(),
            (norm.get("role") or norm.get("rol") or "").strip(),
            (norm.get("operative_role") or norm.get("rol_operativo") or "").strip(),
            (norm.get("password") or norm.get("contrasena") or norm.get("contraseña") or "").strip(),
        ))
    return rows


def _read_xlsx(raw: bytes) -> List[Row]:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    ws = wb.active
    it = ws.iter_rows(values_only=True)
    try:
        header = next(it)
    except StopIteration:
        return []
    cols = [str(h or "").strip().lower() for h in header]

    def val(row, key):
        if key in cols and cols.index(key) < len(row) and row[cols.index(key)] is not None:
            return str(row[cols.index(key)])          # celdas numéricas (p. ej. id de rol) como texto
        return ""

    rows: List[Row] = []
    for r in it:
        rows.append((
            (val(r, "email") or "").strip(),
            (val(r, "full_name") or val(r, "nombre") or "").strip(),
            (val(r, "role") or val(r, "rol") or "").strip(),
            (val(r, "operative_role") or val(r, "rol_operativo") or "").strip(),
            (val(r, "password") or val(r, "contrasena") or val(r, "contraseña") or "").strip(),
        ))
    return rows


Rechazo = Tuple[int, Row, str]     # fila del archivo, datos, observación


def import_users(session: Session, rows, roles_permitidos=None) -> Tuple[int, List[Rechazo]]:
    """Crea los usuarios válidos y devuelve (creados, rechazados). Cada fila se
    valida por separado; una fila rechazada no detiene las demás. `rows` admite
    filas numeradas (fila, Row) o filas simples (se numeran desde 2)."""
    numeradas = [r if isinstance(r[0], int) else (i + 2, r) for i, r in enumerate(rows)]
    creados, rechazados, vistos = 0, [], set()
    for fila, row in numeradas:
        email, full_name, role, orole, pwd = (str(x if x is not None else "").strip() for x in row)
        email = email.lower()
        full_name = " ".join(full_name.split())
        rol_id = resolver_rol(role)
        orol = resolver_orole(orole)
        motivo = None
        if not email:
            motivo = "Falta el correo."
        elif not CORREO_RE.match(email):
            motivo = f"Correo inválido: {email}."
        elif email in vistos:
            motivo = "Correo repetido en el archivo (se creó solo la primera fila)."
        elif not full_name:
            motivo = "Falta el nombre (full_name)."
        elif rol_id is None:
            motivo = f"El rol «{role}» no existe." if role else "Falta el rol (role)."
        elif roles_permitidos is not None and rol_id not in roles_permitidos:
            motivo = f"No puedes asignar el rol «{role}»."
        elif orol is None:
            motivo = (f"El rol operativo «{orole}» no existe (facilitador, gestor o ambos)."
                      if orole else "Falta el rol operativo (operative_role).")
        elif not pwd:
            motivo = "Falta la contraseña."
        elif validate_password(pwd):
            motivo = "La contraseña no cumple la política: " + validate_password(pwd)
        else:
            existente = session.exec(select(User).where(User.email == email)).first()
            if existente is not None:
                motivo = ("El correo pertenece a un usuario eliminado." if existente.deleted_at is not None
                          else "Ya existe un usuario con ese correo.")
        if email:
            vistos.add(email)
        if motivo:
            rechazados.append((fila, (email, full_name, role, orole, ""), motivo))
            continue
        session.add(User(email=email, full_name=full_name, password_hash=hash_password(pwd),
                         rol_id=rol_id, operative_role=orol))
        creados += 1
    session.commit()
    return creados, rechazados


# Reportes de rechazados: en memoria del proceso (una sola réplica), por usuario y
# por 30 minutos. No se guardan en la base ni en disco y no llevan contraseñas.
_REPORTES: Dict[str, Tuple[int, float, bytes]] = {}
_REPORTE_TTL = 30 * 60


def guardar_reporte(user_id: int, rechazados: List[Rechazo]) -> str:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    ahora = time.time()
    for k in [k for k, v in _REPORTES.items() if v[1] < ahora]:
        _REPORTES.pop(k, None)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "rechazados"
    ws.append(["fila", "email", "full_name", "role", "operative_role", "observacion"])
    for fila, (email, nombre, rol, orol, _), motivo in rechazados:
        ws.append([fila, email, nombre, rol, orol, motivo])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="002A3A")
        c.alignment = Alignment(horizontal="center")
    for col, w in zip("ABCDEF", (6, 36, 34, 16, 16, 60)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    token = secrets.token_urlsafe(16)
    _REPORTES[token] = (user_id, ahora + _REPORTE_TTL, buf.getvalue())
    return token


def obtener_reporte(token: str, user_id: int) -> Optional[bytes]:
    r = _REPORTES.get(token or "")
    if not r or r[0] != user_id or r[1] < time.time():
        return None
    return r[2]
