"""Configuración de Jinja2 y helper de render con contexto común."""
from pathlib import Path
from typing import Optional

from fastapi import Request
from fastapi.templating import Jinja2Templates

from . import appsettings, permisos
from .auth import PASSWORD_RULES
from .models import User
from .sesiones import PULSO_SEGUNDOS

TEMPLATES_DIR = Path(__file__).parent / "templates"

CATEGORY_LABELS = {
    "diaria": "Periodicidad diaria",
    "semanal": "Periodicidad semanal",
    "mensual": "Periodicidad mensual",
    "cierre": "Cierre de costos",
    "recordatorio": "Recordatorio por correo",
    "matricula": "Matrícula y adherencia",
}


_IMG_DIR = TEMPLATES_DIR.parent / "static" / "img"


def _find_image(basename: str) -> str:
    """URL de una imagen static/img/<basename>.<ext> (con versión) o '' si no hay."""
    for ext in ("svg", "png", "webp", "jpg", "jpeg"):
        f = _IMG_DIR / f"{basename}.{ext}"
        if f.exists():
            try:
                v = int(f.stat().st_mtime)
            except OSError:
                v = 0
            return f"/static/img/{basename}.{ext}?v={v}"
    return ""


def _global_context(request: Request) -> dict:
    """Context processor: inyecta el contador de notificaciones no leídas y los
    logos de la empresa (si existen) en cada render.
      - logo_url:       logo completo (barra lateral / dentro de la app)
      - logo_login_url: ícono para la pantalla de login
    """
    ctx = {
        "unread_count": 0,
        "logo_url": _find_image("logo"),
        "logo_login_url": _find_image("logo-login") or _find_image("logo"),
    }
    try:
        uid = request.session.get("user_id")
        if uid:
            from .database import engine
            from sqlmodel import Session
            from .services.notifications import unread_count
            with Session(engine) as s:
                ctx["unread_count"] = unread_count(s, uid)
    except Exception:
        pass
    return ctx


def asset(path: str) -> str:
    """URL de un estático con parámetro de versión (mtime) para evitar caché viejo."""
    f = TEMPLATES_DIR.parent / "static" / path
    try:
        v = int(f.stat().st_mtime)
    except OSError:
        v = 0
    return f"/static/{path}?v={v}"


def miles(v, decimales: int = 0) -> str:
    """Número en formato colombiano: miles con punto y decimales con coma
    (200000 -> '200.000'; 0.3 con 2 decimales -> '0,30')."""
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        return str(v)
    texto = f"{v:,.{decimales}f}"                       # 200,000.00 (formato inglés)
    return texto.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def decimal(v, maximo: int = 4) -> str:
    """Número con decimales solo si los tiene: 0.3 -> '0,3'; 4000 -> '4.000'."""
    t = miles(v, maximo)
    return t.rstrip("0").rstrip(",") if "," in t else t


def cop(v) -> str:
    """Pesos colombianos: $200.000 (sin decimales)."""
    return "$" + miles(round(float(v or 0)))


def usd(v) -> str:
    """Dólares: US$0,0600 si es menos de 1 dólar (4 decimales); US$12,50 si no."""
    v = float(v or 0)
    return "US$" + miles(v, 4 if 0 < abs(v) < 1 else 2)


templates = Jinja2Templates(directory=str(TEMPLATES_DIR), context_processors=[_global_context])
templates.env.filters["miles"] = miles
templates.env.filters["decimal"] = decimal
templates.env.filters["cop"] = cop
templates.env.filters["usd"] = usd
templates.env.globals["app_name"] = ""  # lo fija el arranque (lifespan) desde settings
templates.env.globals["category_labels"] = CATEGORY_LABELS
templates.env.globals["asset"] = asset


def csrf_token(request: Request) -> str:
    """Token CSRF de la sesión (ver app/csrf.py)."""
    from .csrf import token
    try:
        return token(request.session)
    except AssertionError:          # sin SessionMiddleware (no debería pasar)
        return ""


templates.env.globals["csrf_token_de"] = csrf_token


def render(request: Request, template: str, user: Optional[User] = None, **ctx):
    theme = "system"
    if user is not None:
        theme = user.theme.value if hasattr(user.theme, "value") else str(user.theme)
    base = {
        "request": request,
        "user": user,
        "theme": theme,
        "ai_enabled": appsettings.ai_enabled(),
        "smtp_enabled": appsettings.smtp_enabled(),
        # Menú, accesos de Inicio y botones según los permisos del rol (app/permisos.py)
        "perms": permisos.de_rol(user.rol_id) if user is not None else set(),
        "es_superadmin": permisos.es_superadmin(user.rol_id) if user is not None else False,
        "modulos": permisos.MODULOS,
        "menu_ver": permisos.menu_visibles(permisos.de_rol(user.rol_id)) if user is not None else set(),
        "grupos": permisos.GRUPOS,
        "forms_negados": permisos.formularios_negados(user),
        "rol_nombre": permisos.nombre(user.rol_id) if user is not None else "",
        "pass_rules": PASSWORD_RULES,
        "csrf_token": csrf_token(request),
        "sesion_pulso": PULSO_SEGUNDOS,
    }
    base.update(ctx)
    resp = templates.TemplateResponse(request, template, base)
    if user is not None:
        # Páginas con datos del usuario: el navegador no las guarda ni las muestra
        # desde la caché (ni con "Atrás" tras cerrar sesión, ni al restaurar pestañas).
        resp.headers["Cache-Control"] = "no-store"
    return resp
