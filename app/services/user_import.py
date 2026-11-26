"""Carga masiva de usuarios desde CSV o XLSX.

Normaliza los encabezados (admite espacios antes/después y mayúsculas) y mapea
los roles del cliente ("Colaborador", "Facilitador Metodológico",
"Gestor de Proyecto", …) a los valores internos del sistema.
"""
import csv
import io
from typing import List, Tuple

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
    rows = [r for r in rows if any((c or "").strip() for c in r)]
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
        if key in cols:
            return row[cols.index(key)]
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


def import_users(session: Session, rows: List[Row]) -> Tuple[int, int, int]:
    """Crea los usuarios que no existan. Devuelve (creados, omitidos, contraseñas inválidas)."""
    created = skipped = invalid_pwd = 0
    for email, full_name, role, orole, pwd in rows:
        email = (email or "").strip().lower()
        if not email or session.exec(select(User).where(User.email == email)).first():
            skipped += 1
            continue
        pwd = (pwd or "").strip()
        if not pwd:
            skipped += 1
            continue
        if validate_password(pwd):
            invalid_pwd += 1
            continue
        session.add(User(
            email=email,
            full_name=full_name,
            password_hash=hash_password(pwd),
            rol_id=normalize_role(role),
            operative_role=normalize_orole(orole),
        ))
        created += 1
    session.commit()
    return created, skipped, invalid_pwd
