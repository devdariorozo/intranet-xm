"""Tarea 1962 · Cierre de sesión real: cookie de sesión del navegador, sesión del
lado del servidor, inactividad y cierre al cerrar pestañas o el navegador."""
from datetime import timedelta

import pytest
from sqlmodel import select

from tests.conftest import ADMIN_PASSWORD, _csrf_client


def _login(app, email):
    c = _csrf_client(app)
    r = c.post("/login", data={"email": email, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert r.status_code == 303
    return c, r


def _ultima(email):
    """Sesión más reciente de ese usuario."""
    from app.database import new_session
    from app.models import SesionUsuario, User
    with new_session() as s:
        uid = s.exec(select(User.id).where(User.email == email)).one()
        return s.exec(select(SesionUsuario).where(SesionUsuario.ses_usuario_id == uid)
                      .order_by(SesionUsuario.ses_creada_at.desc())).first()


def _mover(ses_id, **campos):
    """Corre en el tiempo los campos de una sesión (ej. actividad hace 31 min)."""
    from app.database import new_session
    from app.models import SesionUsuario, now
    with new_session() as s:
        ses = s.get(SesionUsuario, ses_id)
        for k, delta in campos.items():
            setattr(ses, k, None if delta is None else now() - delta)
        s.add(ses)
        s.commit()


@pytest.fixture()
def usuario(app):
    """Colaborador propio para estas pruebas (no altera las sesiones del admin)."""
    from app.auth import hash_password
    from app.database import new_session
    from app.models import OperativeRole, Role, User
    email = "sesion@test.local"
    with new_session() as s:
        u = s.exec(select(User).where(User.email == email)).first()
        if u is None:
            u = User(email=email, full_name="Usuario sesión", password_hash=hash_password(ADMIN_PASSWORD),
                     rol_id=Role.colaborador, operative_role=OperativeRole.ambos)
        u.is_active, u.deleted_at = True, None
        s.add(u)
        s.commit()
    return email


def test_cookie_sin_max_age(app, usuario):
    _, r = _login(app, usuario)
    cookie = r.headers["set-cookie"].lower()
    assert "max-age" not in cookie and "expires" not in cookie   # se borra al cerrar el navegador
    assert "httponly" in cookie


def test_cerrar_sesion_invalida_la_cookie_copiada(app, usuario):
    c, _ = _login(app, usuario)
    copia = dict(c.cookies)
    assert c.get("/", follow_redirects=False).status_code == 200
    c.get("/logout", follow_redirects=False)
    otro = _csrf_client(app, cookies=copia)          # alguien que copió la cookie
    assert otro.get("/", follow_redirects=False).headers["location"].startswith("/login")
    assert _ultima(usuario).ses_motivo == "salida"


def test_inactividad_cierra_la_sesion(app, usuario):
    c, _ = _login(app, usuario)
    ses = _ultima(usuario)
    _mover(ses.ses_id, ses_actividad_at=timedelta(minutes=31))
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?motivo=inactividad"
    assert "por inactividad" in c.get(r.headers["location"]).text
    assert _ultima(usuario).ses_motivo == "inactividad"


def test_el_pulso_no_cuenta_como_actividad(app, usuario):
    import re
    c, _ = _login(app, usuario)
    tk = {"X-CSRF-Token": re.search(r'name="csrf-token" content="([^"]+)"', c.get("/").text).group(1)}
    assert c.post("/sesion/pulso", headers=tk).json()["ok"] is True
    _mover(_ultima(usuario).ses_id, ses_actividad_at=timedelta(minutes=31))
    r = c.post("/sesion/pulso", headers=tk)
    assert r.status_code == 401 and r.json()["login"] == "/login?motivo=inactividad"


def test_sin_pestanas_abiertas_se_cierra(app, usuario):
    c, _ = _login(app, usuario)
    _mover(_ultima(usuario).ses_id, ses_pulso_at=timedelta(minutes=4))   # navegador cerrado / equipo apagado
    r = c.get("/", follow_redirects=False)
    assert r.headers["location"] == "/login?motivo=navegador_cerrado"


def test_cerrar_la_ultima_pestana(app, usuario):
    c, _ = _login(app, usuario)
    assert c.post("/sesion/cerrando").status_code == 204
    ses = _ultima(usuario)
    assert ses.ses_cierre_pendiente_at is not None
    _mover(ses.ses_id, ses_cierre_pendiente_at=timedelta(seconds=20), ses_pulso_at=timedelta(seconds=30))
    assert c.get("/", follow_redirects=False).headers["location"] == "/login?motivo=navegador_cerrado"


def test_recargar_o_otra_pestana_mantiene_la_sesion(app, usuario):
    c, _ = _login(app, usuario)
    c.post("/sesion/cerrando")                       # una pestaña se cerró o recargó...
    assert c.get("/", follow_redirects=False).status_code == 200   # ...y llegó otra señal a tiempo
    assert _ultima(usuario).ses_cierre_pendiente_at is None
    c.post("/sesion/cerrando")
    assert c.post("/sesion/pulso").json()["ok"] is True             # otra pestaña sigue abierta
    _mover(_ultima(usuario).ses_id, ses_pulso_at=timedelta(seconds=5))
    assert c.get("/", follow_redirects=False).status_code == 200


def test_cierre_con_navegador_desactivado(app, usuario):
    from app import appsettings
    from app.database import new_session
    from app.models import Setting
    with new_session() as s:
        fila = s.get(Setting, "sesion_cerrar_con_navegador")
        fila.value = "false"
        s.add(fila)
        s.commit()
        appsettings.load(s)
    try:
        c, _ = _login(app, usuario)
        _mover(_ultima(usuario).ses_id, ses_pulso_at=timedelta(hours=2))
        assert c.get("/", follow_redirects=False).status_code == 200   # solo cuenta la inactividad
    finally:
        with new_session() as s:
            fila = s.get(Setting, "sesion_cerrar_con_navegador")
            fila.value = "true"
            s.add(fila)
            s.commit()
            appsettings.load(s)


def test_desactivar_usuario_cierra_sus_sesiones(app, usuario, admin_client):
    from app.database import new_session
    from app.models import User
    c, _ = _login(app, usuario)
    with new_session() as s:
        uid = s.exec(select(User.id).where(User.email == usuario)).one()
    admin_client.post(f"/admin/usuarios/{uid}/toggle", follow_redirects=False)
    assert _ultima(usuario).ses_motivo == "usuario_inactivo"
    assert c.get("/", follow_redirects=False).headers["location"].startswith("/login")


def test_paginas_con_sesion_no_quedan_en_cache(app, usuario):
    c, _ = _login(app, usuario)
    assert c.get("/").headers.get("cache-control") == "no-store"


def test_configuracion_de_cierre_de_sesion(app, super_client):
    from app import appsettings
    page = super_client.get("/admin/configuracion").text
    assert 'name="sesion_inactividad_minutos"' in page and 'name="sesion_cerrar_con_navegador"' in page
    datos = {"app_name": appsettings.get("app_name"), "base_url": appsettings.get("base_url"),
             "app_env": appsettings.get("app_env"), "sesion_inactividad_minutos": "45",
             "sesion_cerrar_con_navegador": "false"}          # casilla desmarcada: solo llega el oculto
    r = super_client.post("/admin/configuracion", data=datos, follow_redirects=False)
    assert "ok=" in r.headers["location"]
    assert appsettings.get_int("sesion_inactividad_minutos") == 45
    assert appsettings.get_bool("sesion_cerrar_con_navegador") is False
    datos.update(sesion_inactividad_minutos="2")              # fuera de rango
    assert "err=" in super_client.post("/admin/configuracion", data=datos, follow_redirects=False).headers["location"]
    datos.update(sesion_inactividad_minutos="30", sesion_cerrar_con_navegador=["false", "true"])
    super_client.post("/admin/configuracion", data=datos, follow_redirects=False)
    assert appsettings.get_int("sesion_inactividad_minutos") == 30
    assert appsettings.get_bool("sesion_cerrar_con_navegador") is True
