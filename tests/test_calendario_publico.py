"""Tarea 1962 · Enlace público del calendario: solo lectura, sin sesión."""
from datetime import date

from tests.conftest import _csrf_client


def _clave():
    from app import appsettings
    return appsettings.get("calendario_publico_clave")


def test_nace_desactivado_con_clave_generada(app):
    from app import appsettings
    assert appsettings.get_bool("calendario_publico_activo") is False
    assert len(_clave()) >= 24
    assert _csrf_client(app).get(f"/calendario/publico/{_clave()}").status_code == 404


def test_activar_ver_sin_sesion_regenerar_y_desactivar(app, admin_client):
    from app.database import new_session
    from app.models import CalendarEvent
    hoy = date.today()
    with new_session() as s:
        s.add(CalendarEvent(event_date=hoy, title="Evento visible al cliente", description="Detalle público"))
        s.commit()

    r = admin_client.post("/admin/calendario/publico", data={"accion": "activar"}, follow_redirects=False)
    assert "ok=" in r.headers["location"]
    clave = _clave()
    assert f"/calendario/publico/{clave}" in admin_client.get("/admin/calendario").text

    anonimo = _csrf_client(app)                         # cliente externo: sin sesión
    mes = anonimo.get(f"/calendario/publico/{clave}?year={hoy.year}&month={hoy.month}")
    assert mes.status_code == 200 and "Evento visible al cliente" in mes.text
    assert mes.headers["x-robots-tag"].startswith("noindex") and mes.headers["cache-control"] == "no-store"
    assert "Cerrar sesión" not in mes.text and "admin@" not in mes.text      # sin menú ni datos de usuarios
    lista = anonimo.get(f"/calendario/publico/{clave}?year={hoy.year}&month={hoy.month}&vista=lista")
    assert lista.status_code == 200 and "Detalle público" in lista.text
    assert anonimo.get("/calendario/publico/clave-falsa").status_code == 404
    assert anonimo.get("/calendario", follow_redirects=False).status_code == 303   # el resto sigue con login

    admin_client.post("/admin/calendario/publico", data={"accion": "regenerar"})
    assert _clave() != clave
    assert anonimo.get(f"/calendario/publico/{clave}").status_code == 404             # el anterior ya no sirve
    assert anonimo.get(f"/calendario/publico/{_clave()}").status_code == 200

    admin_client.post("/admin/calendario/publico", data={"accion": "desactivar"})
    assert anonimo.get(f"/calendario/publico/{_clave()}").status_code == 404


def test_solo_con_permiso_de_editar_el_calendario(app, client):
    r = client.post("/admin/calendario/publico", data={"accion": "activar"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
