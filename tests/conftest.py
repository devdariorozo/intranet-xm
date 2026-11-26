"""Configuración de pruebas: base de datos temporal aislada y cliente de prueba.

La base de prueba es SQLite: `init_db()` crea las tablas y carga los datos base
de `migraciones/` (settings y preguntas rápidas), así que la configuración de las
pruebas sale de la misma fuente que en QA/PRO. Como en todos los ambientes, el
admin vive solo en la tabla `users`: aquí se inserta uno de prueba.
"""
import os
import tempfile
from pathlib import Path

import pytest

# Configura el entorno ANTES de importar la app (settings se cachea al importar).
_TMP = Path(tempfile.gettempdir()) / "pulse_test.db"
if _TMP.exists():
    _TMP.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP.as_posix()}"
_LOGS = Path(tempfile.mkdtemp(prefix="pulse_logs_"))   # los logs de prueba no van a data/logs
ADMIN_EMAIL = "admin@test.local"
ADMIN_PASSWORD = "Prueba#Local2026"  # solo para la base temporal de pruebas
SUPER_EMAIL = "superadmin@test.local"   # rol superadmin (parte técnica)


@pytest.fixture(scope="session")
def app():
    from app import logs
    logs.LOG_DIR = _LOGS
    from app.main import app as fastapi_app  # noqa: WPS433
    from app.database import init_db, new_session
    from app.seed import seed
    from app import appsettings
    from app.auth import hash_password
    from app.models import OperativeRole, Role, User
    init_db()          # en SQLite también carga la configuración base de migraciones/
    from sqlmodel import select
    with new_session() as session:
        # La migración de datos crea la cuenta Superadministrador real (su clave no
        # está en el repo): en pruebas se desactiva y se usa SUPER_EMAIL.
        real = session.exec(select(User).where(User.email == "superadmin@groupcosbpo.com")).first()
        assert real is not None and real.rol_id == Role.superadmin
        real.is_active = False
        session.add(real)
        session.add(User(email=ADMIN_EMAIL, full_name="Admin de prueba",
                         password_hash=hash_password(ADMIN_PASSWORD),
                         rol_id=Role.admin, operative_role=OperativeRole.ambos))
        session.add(User(email=SUPER_EMAIL, full_name="Superadministrador de prueba",
                         password_hash=hash_password(ADMIN_PASSWORD),
                         rol_id=Role.superadmin, operative_role=OperativeRole.ambos))
        session.commit()
    seed()
    with new_session() as session:
        appsettings.load(session)   # el TestClient sin "with" no ejecuta el arranque
    return fastapi_app


def _csrf_client(app, **kw):
    """TestClient que envía el token CSRF como lo hace el navegador: lo toma de
    la meta `csrf-token` de una página y lo manda en la cabecera X-CSRF-Token."""
    import re
    from starlette.testclient import TestClient

    class CsrfClient(TestClient):
        def request(self, method, url, *args, **kwargs):
            if method.upper() not in ("GET", "HEAD", "OPTIONS"):
                headers = dict(kwargs.pop("headers", None) or {})
                if "X-CSRF-Token" not in headers:
                    page = super().request("GET", "/login", follow_redirects=True).text
                    m = re.search(r'name="csrf-token" content="([^"]+)"', page) or \
                        re.search(r'name="csrf_token" value="([^"]+)"', page)
                    headers["X-CSRF-Token"] = m.group(1) if m else ""
                kwargs["headers"] = headers
            return super().request(method, url, *args, **kwargs)
    return CsrfClient(app, **kw)


@pytest.fixture(scope="session")
def admin_email(app):
    return ADMIN_EMAIL


@pytest.fixture()
def client(app):
    return _csrf_client(app)


@pytest.fixture()
def admin_client(app, admin_email):
    c = _csrf_client(app)
    r = c.post("/login", data={"email": admin_email, "password": ADMIN_PASSWORD},
               follow_redirects=False)
    assert r.status_code == 303
    return c


@pytest.fixture()
def super_client(app):
    c = _csrf_client(app)
    r = c.post("/login", data={"email": SUPER_EMAIL, "password": ADMIN_PASSWORD},
               follow_redirects=False)
    assert r.status_code == 303
    return c
