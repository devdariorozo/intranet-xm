"""Guardado de archivos subidos (imágenes de tips y lecciones).

Los archivos se guardan en data/uploads/ (fuera del control de versiones) y se
sirven en /uploads/<archivo>. Se valida extensión y tamaño para evitar abusos.
"""
import secrets
from pathlib import Path
from typing import Optional

from fastapi import UploadFile

UPLOAD_DIR = Path("data/uploads")
ALLOWED_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
MAX_BYTES = 5 * 1024 * 1024  # 5 MB


def save_image(file: Optional[UploadFile]) -> str:
    """Guarda una imagen y devuelve su ruta pública (/uploads/...) o '' si no aplica."""
    if file is None or not file.filename:
        return ""
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXT:
        return ""
    raw = file.file.read()
    if not raw or len(raw) > MAX_BYTES:
        return ""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(8)}{ext}"
    (UPLOAD_DIR / name).write_bytes(raw)
    return f"/uploads/{name}"


def delete_image(public_path: str) -> None:
    """Elimina una imagen previamente guardada (best-effort)."""
    if not public_path or not public_path.startswith("/uploads/"):
        return
    target = UPLOAD_DIR / Path(public_path).name
    try:
        target.unlink(missing_ok=True)
    except Exception:
        pass
