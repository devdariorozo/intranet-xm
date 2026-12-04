"""Punto de entrada de la intranet PULSE (FastAPI)."""
from contextlib import asynccontextmanager
import os
from pathlib import Path

import itsdangerous
from fastapi import FastAPI, HTTPException, Request
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import appsettings, logs
from .antidoble import AntiDobleEnvioMiddleware
from .cabeceras import CabecerasSeguridadMiddleware
from .csrf import CSRFMiddleware
from .database import init_db, new_session
from .routers import auth_routes, pages, admin, account
from .services.scheduler import start_scheduler, shutdown_scheduler
from .templating import render, templates

STATIC_DIR = Path(__file__).parent / "static"


class RuntimeSessionMiddleware(SessionMiddleware):
    """SessionMiddleware que lee la secret_key y el modo HTTPS desde la BD en cada
    request (la configuración vive en la tabla `settings` y se carga en `lifespan`,
    antes de servir peticiones)."""

    def __init__(self, app, **kwargs):
        self.app = app
        self.session_cookie = kwargs.get("session_cookie", "session")
        # Sin Max-Age: cookie de sesión del navegador (se borra al cerrarlo). La
        # vigencia real la controla el servidor (app/sesiones.py, tabla tbl_sesion).
        self.max_age = None
        self.path = kwargs.get("path", "/")
        self._same_site = kwargs.get("same_site", "lax")
        self._domain = kwargs.get("domain")

    @property
    def signer(self):
        return itsdangerous.TimestampSigner(str(appsettings.get("secret_key")))

    @property
    def security_flags(self):
        flags = "httponly; samesite=" + self._same_site
        if not appsettings.is_dev():
            flags += "; secure"
        if self._domain:
            flags += f"; domain={self._domain}"
        return flags


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Las migraciones ya corrieron al importar app.database (en desarrollo se
    # aplican; en QA/PRO se reportan). Aquí: tablas de respaldo, datos que no van
    # en SQL (secret_key, admin) y carga + validación de la configuración.
    init_db()
    from .seed import seed
    seed()
    try:
        with new_session() as session:
            appsettings.load(session)   # ConfigError = la app no arranca y dice qué falta
    except appsettings.ConfigError as exc:
        logs.critical("arranque", "SYS-004", str(exc))
        raise
    templates.env.globals["app_name"] = appsettings.get("app_name")
    start_scheduler()
    logs.info("arranque", "SYS-001", f"Aplicación iniciada (app_env={appsettings.get('app_env')}, "
              f"configuración {appsettings.VERSION['hash']})")
    yield
    shutdown_scheduler()


# Documentación automática (/docs, /redoc, /openapi.json) solo en Local: en QA/PRO
# respondería sin login con el listado de todas las rutas. El entorno vive en la BD
# (settings.app_env), así que se decide en cada petición y no al crear la app.
app = FastAPI(title="PULSE · Intranet XM ISA", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/openapi.json", include_in_schema=False)
def openapi_local():
    if not appsettings.is_dev():
        raise HTTPException(status_code=404)
    return JSONResponse(app.openapi())


@app.get("/docs", include_in_schema=False)
def docs_local():
    if not appsettings.is_dev():
        raise HTTPException(status_code=404)
    return get_swagger_ui_html(openapi_url="/openapi.json", title=app.title)


@app.get("/redoc", include_in_schema=False)
def redoc_local():
    if not appsettings.is_dev():
        raise HTTPException(status_code=404)
    return get_redoc_html(openapi_url="/openapi.json", title=app.title)

# Orden: la sesión envuelve a CSRF (CSRF necesita la sesión ya cargada).
# Orden: el último agregado es el más externo. Sesión -> CSRF -> anti envíos dobles -> app.
app.add_middleware(AntiDobleEnvioMiddleware)
app.add_middleware(CSRFMiddleware)
# SESSION_COOKIE: nombre de la cookie (por defecto "session"). Sirve para correr dos
# instancias en el mismo host (p. ej. localhost:9000 y :9001): las cookies no se
# separan por puerto y una pisaría la sesión de la otra.
app.add_middleware(RuntimeSessionMiddleware, session_cookie=os.getenv("SESSION_COOKIE") or "session")
# Más externo: cabeceras de seguridad (HSTS, nosniff, anti-iframe...) en toda respuesta.
app.add_middleware(CabecerasSeguridadMiddleware)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Imágenes subidas (tips, lecciones) — se crea la carpeta si no existe
UPLOAD_DIR = Path("data/uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

app.include_router(auth_routes.router)
app.include_router(account.router)
app.include_router(pages.router)
app.include_router(admin.router)


@app.exception_handler(401)
async def unauthorized_handler(request: Request, exc):
    """Sin sesión → a login (con el motivo si la sesión acaba de vencer)."""
    from . import sesiones
    motivo = getattr(request.state, sesiones.CLAVE_MOTIVO, "")
    return RedirectResponse("/login" + (f"?motivo={motivo}" if motivo else ""), status_code=303)


@app.exception_handler(403)
async def forbidden_handler(request: Request, exc):
    resp = render(request, "error.html", code=403,
                  message="No tienes permisos para acceder a esta sección.")
    resp.status_code = 403
    return resp


@app.exception_handler(Exception)
async def unhandled_handler(request: Request, exc: Exception):
    """Error no controlado: queda en el log con un ref y el usuario ve ese ref
    para reportarlo (soporte lo busca en Admin → Logs o en Grafana)."""
    ref = logs.error("http", "SYS-500", f"{request.method} {request.url.path}: "
                     f"{type(exc).__name__}: {str(exc)[:300]}")
    try:
        from .services.alertas import alertar
        with new_session() as s:
            alertar(s, "error_critico", f"{request.method} {request.url.path} · {type(exc).__name__} · ref {ref}. "
                    "Revisa Logs con esa referencia.", horas=1)
    except Exception:  # noqa: BLE001
        pass
    resp = render(request, "error.html", code=500,
                  message=f"Ocurrió un error inesperado. Si se repite, repórtalo con la referencia {ref}.")
    resp.status_code = 500
    return resp


@app.get("/health")
def health():
    from .database import POOL_CONFIG
    from . import migrate
    return {"status": "ok", "app": appsettings.get("app_name"),
            "settings_version": appsettings.VERSION["hash"],
            "settings_loaded_at": appsettings.VERSION["loaded_at"],
            "settings_sync_errors": appsettings.VERSION["errors"],
            "db_pool": POOL_CONFIG,
            "migrations_pending": migrate.STATE["pending"]}
