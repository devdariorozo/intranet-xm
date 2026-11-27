"""Pruebas de humo y de flujos clave de PULSE (versión reducida: calendario + asistente)."""
from datetime import date


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["settings_version"]


def test_home_requires_auth(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].endswith("/login")


def test_login_page(client):
    r = client.get("/login")
    assert r.status_code == 200
    assert "Ingresar" in r.text


def test_login_wrong_password(client, admin_email):
    r = client.post("/login", data={"email": admin_email, "password": "mala"})
    assert "incorrect" in r.text.lower()


def test_password_hashing_roundtrip():
    from app.auth import hash_password, verify_password
    h = hash_password("clave-larga-de-prueba")
    assert verify_password("clave-larga-de-prueba", h)
    assert not verify_password("otra", h)


def test_collaborator_pages(admin_client):
    for path in ["/", "/calendario", "/asistente", "/perfil", "/notificaciones"]:
        r = admin_client.get(path)
        assert r.status_code == 200, path


def test_admin_pages(admin_client, super_client):
    for path in ["/admin/usuarios", "/admin/calendario", "/admin/kb", "/admin/ia",
                 "/admin/configuracion"]:
        assert admin_client.get(path).status_code == 200, path
        assert super_client.get(path).status_code == 200, path
    assert super_client.get("/admin/logs").status_code == 200


def test_calendar_navigation(admin_client):
    r = admin_client.get("/calendario?year=2026&month=1")
    assert r.status_code == 200
    # Enero 2026: el 1 es festivo (Año Nuevo)
    assert "Año Nuevo" in r.text


def test_assistant_stream_answers(admin_client):
    r = admin_client.post("/asistente/stream",
                          data={"message": "¿Qué es la matrícula?", "mode": "ask"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert r.text.strip()


def test_assistant_history_persists(admin_client):
    admin_client.post("/asistente/stream", data={"message": "documentos matrícula", "mode": "ask"})
    r = admin_client.get("/asistente")
    assert "documentos matrícula" in r.text
    admin_client.post("/asistente/limpiar")
    r2 = admin_client.get("/asistente")
    assert "documentos matrícula" not in r2.text


def test_profile_password_change_wrong_current(admin_client):
    r = admin_client.post("/perfil/password", data={
        "current": "mala", "new": "nuevaClave1", "confirm": "nuevaClave1"},
        follow_redirects=False)
    assert r.status_code == 303 and "err=" in r.headers["location"]


def test_ai_config_and_csv_import(admin_client, super_client):
    super_client.post("/admin/configuracion/ia", data={
        "api_key": "", "base_url": "", "model": "gpt-4o-mini",
        "embedding_model": "text-embedding-3-small"})
    assert admin_client.get("/admin/ia").status_code == 200
    csv_body = ("email,full_name,role,operative_role,password\n"
                "nuevo@test.local,Nuevo User,colaborador,gestor,ClaveValida2026!\n")
    admin_client.post("/admin/usuarios/importar",
                      files={"file": ("users.csv", csv_body, "text/csv")})
    assert "nuevo@test.local" in admin_client.get("/admin/usuarios").text


def test_create_event(admin_client):
    admin_client.post("/admin/calendario/crear", data={
        "event_date": "2026-09-15", "category": "matricula",
        "title": "Evento test", "description": "demo",
    })
    r = admin_client.get("/calendario?year=2026&month=9")
    assert "Evento test" in r.text


def test_non_admin_blocked(client):
    r = client.get("/admin/usuarios", follow_redirects=False)
    assert r.status_code in (302, 303)


# --------------------------------------------------------------------------- #
# Configuración: valores inválidos no llegan a la base
# --------------------------------------------------------------------------- #
def test_invalid_setting_rejected():
    from app import appsettings
    data = dict(appsettings.all_settings())
    data["smtp_port"] = "abc"
    data["mailing_daily_recipients"] = "3,x"
    problems = " ".join(appsettings.validate(data))
    assert "smtp_port" in problems and "mailing_daily_recipients" in problems


# --------------------------------------------------------------------------- #
# H1: el correo diario solo sale a los destinatarios configurados
# --------------------------------------------------------------------------- #
def _set(key, value):
    from app import appsettings
    from app.database import new_session
    from app.models import Setting
    with new_session() as s:
        row = s.get(Setting, key)
        row.value = value
        s.add(row)
        s.commit()
        appsettings.load(s)


def test_daily_mailing_only_configured_recipients(admin_client, monkeypatch, tmp_path):
    from sqlmodel import select
    from app import appsettings
    from app.database import new_session
    from app.models import CalendarEvent, MailLog, User
    from app.services import mailer, scheduler

    monkeypatch.setattr(mailer, "MAIL_DIR", tmp_path)          # mockup fuera del repo
    with new_session() as s:
        users = [User(email=f"h1.{i}@test.local", full_name=f"H1 {i}") for i in range(3)]
        s.add_all(users)
        s.add(CalendarEvent(event_date=date.today(), title="Evento H1"))
        s.commit()
        ids = [u.id for u in users]
        before = len(s.exec(select(MailLog)).all())

    def new_logs():
        with new_session() as s:
            return s.exec(select(MailLog)).all()[before:]

    prev = {k: appsettings.get(k) for k in ("mailing_daily_enabled", "mailing_daily_recipients")}
    try:
        # Encendido pero sin destinatarios: no sale nada (antes: a todos los activos).
        _set("mailing_daily_enabled", "true")
        _set("mailing_daily_recipients", "")
        scheduler._daily_calendar_job()
        assert new_logs() == []

        # Guardados desde Admin: 2 válidos + 1 inexistente (se descarta).
        r = admin_client.post("/admin/configuracion/correo-diario",
                              data={"recipient_ids": [str(ids[0]), str(ids[1]), "999999"]},
                              follow_redirects=False)
        assert r.status_code == 303
        assert appsettings.get_ids("mailing_daily_recipients") == ids[:2]

        scheduler._daily_calendar_job()
        logs = new_logs()
        assert len(logs) == 1
        sent_to = {e.strip() for e in logs[0].recipients.split(",")}
        assert sent_to == {"h1.0@test.local", "h1.1@test.local"}

        # Pausado: no sale nada aunque haya destinatarios.
        _set("mailing_daily_enabled", "false")
        scheduler._daily_calendar_job()
        assert len(new_logs()) == 1
    finally:
        for k, v in prev.items():
            _set(k, v)


# --------------------------------------------------------------------------- #
# H2: el adjunto no se embebe y el modelo local no se carga si la base es remota
# --------------------------------------------------------------------------- #
def test_attachment_not_sent_to_embeddings(admin_client, monkeypatch):
    import json
    from app.database import new_session
    from app.models import KBChunk, KBDocument
    from app.services import ai

    with new_session() as s:
        doc = KBDocument(title="Doc H2")
        s.add(doc)
        s.commit()
        s.add(KBChunk(document_id=doc.id, ordinal=0, content="plantilla IEP matrícula",
                      embedding=json.dumps([0.1] * 1536)))
        s.commit()

    seen = []

    def fake_embed(session, texts, allow_local=True):
        seen.append((texts, allow_local))
        return None                      # proveedor remoto "falla"

    monkeypatch.setattr(ai, "_embed", fake_embed)
    big = ("Texto largo del adjunto. " * 3000).encode()       # ~75.000 caracteres
    r = admin_client.post("/asistente/stream",
                          data={"message": "Resume este documento", "mode": "ask"},
                          files={"file": ("acta.txt", big, "text/plain")})
    assert r.status_code == 200
    assert seen, "debía intentar embeber la consulta"
    for texts, allow_local in seen:
        assert all(len(t) <= 2000 for t in texts)   # solo la consulta, nunca el adjunto
        assert allow_local is False                 # base con vectores de OpenAI (1536)
    assert ai._local_model is None


# --------------------------------------------------------------------------- #
# Blindaje: fuera de desarrollo nunca se carga el modelo local de embeddings
# --------------------------------------------------------------------------- #
def test_no_local_model_outside_development(admin_client, monkeypatch):
    from app import appsettings
    from app.database import new_session
    from app.models import KBChunk, KBDocument
    from app.services import ai
    from sqlmodel import select

    def boom():
        raise AssertionError("no debía cargar el modelo local fuera de desarrollo")

    monkeypatch.setattr(appsettings, "is_dev", lambda: False)
    monkeypatch.setattr(ai, "_get_local_embedder", boom)
    monkeypatch.setattr(ai, "_client_and_release", lambda session: (None, {}))  # OpenAI no disponible
    with new_session() as s:
        doc = KBDocument(title="Doc sin vectores")
        s.add(doc)
        s.commit()
        n = ai.index_document(s, doc, "Procedimiento de matrícula. " * 50)
        chunks = s.exec(select(KBChunk).where(KBChunk.document_id == doc.id)).all()
    assert n > 0 and all(c.embedding == "" for c in chunks)   # queda para búsqueda léxica
    assert ai._local_model is None


def test_assistant_provider_error_is_logged(admin_client, monkeypatch, capsys):
    from app import appsettings
    from app.services import ai

    def failing(*args, **kwargs):
        raise RuntimeError("proveedor caído")
        yield  # noqa: unreachable (generador)

    monkeypatch.setattr(ai, "answer_stream", failing)
    r = admin_client.post("/asistente/stream", data={"message": "hola", "mode": "ask"})     # también en Local
    assert r.status_code == 200
    assert "no pudo responder" in r.text and "proveedor caído" not in r.text    # mensaje claro, sin detalle técnico
    assert "Referencia:" in r.text and "RuntimeError" not in r.text
    assert "| IA-001 |" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# Registro de eventos: formato estándar, archivo diario y lectura
# --------------------------------------------------------------------------- #
def test_log_line_format_and_daily_file(monkeypatch, tmp_path, capsys):
    from datetime import datetime, timedelta, timezone
    from app import logs

    monkeypatch.setattr(logs, "LOG_DIR", tmp_path)
    monkeypatch.setattr(logs, "_state", {"day": None, "fh": None})
    co = timezone(timedelta(hours=-5))
    day1 = datetime(2026, 11, 24, 23, 59, 58, tzinfo=co)
    monkeypatch.setattr(logs, "_now", lambda: day1)
    ref = logs.error("correo.envio", "MAIL-003",
                     "Falló para laura.perez@cliente.com\ncon | separador")
    out = capsys.readouterr().out.strip().splitlines()[-1]
    f1 = tmp_path / "intranet-xm-2026-11-24.log"
    assert f1.exists() and f1.read_text().strip() == out          # archivo = salida estándar
    row = logs.parse(out)
    assert row["ts"] == "2026-11-24 23:59:58 -05:00" and row["level"] == "ERROR"
    assert row["code"] == "MAIL-003" and row["ref"] == ref and row["action"]   # acción del catálogo
    assert "laura.perez" not in out and "l***@cliente.com" in out              # correo enmascarado
    assert "\n" not in out.strip() and out.count(" | ") == 6                    # una sola línea

    # Pasada la medianoche (hora de Colombia) se abre el archivo del nuevo día.
    monkeypatch.setattr(logs, "_now", lambda: day1 + timedelta(seconds=3))
    logs.info("arranque", "SYS-001", "otro día")
    assert (tmp_path / "intranet-xm-2026-11-25.log").exists()
    assert logs.available_days()[0].isoformat() == "2026-11-25"               # más reciente primero

    # Lectura: del más reciente al más antiguo, con filtros.
    for i in range(3):
        logs.info("prueba", "SYS-001", f"evento {i}")
    from datetime import date
    rows = list(logs.read(date(2026, 11, 25)))
    assert [r["message"] for r in rows[:3]] == ["evento 2", "evento 1", "evento 0"]
    assert list(logs.read(date(2026, 11, 24), levels={"INFO"})) == []
    assert len(list(logs.read(date(2026, 11, 24), text="mail-003"))) == 1


def test_unhandled_error_shows_reference(admin_client, monkeypatch, capsys):
    from app.routers import pages

    def broken(*a, **k):
        raise RuntimeError("fallo inesperado")

    monkeypatch.setattr(pages, "holiday_name", broken)
    from starlette.testclient import TestClient
    from app.main import app
    c = TestClient(app, raise_server_exceptions=False)
    c.cookies = admin_client.cookies
    r = c.get("/calendario")
    assert r.status_code == 500 and "referencia" in r.text
    assert "| SYS-500 |" in capsys.readouterr().out


def test_admin_logs_view_and_download(super_client, client):
    admin_client = super_client
    from app import logs
    ref = logs.error("prueba.vista", "MAIL-003", "evento para la vista de logs")
    logs.info("prueba.vista", "SYS-001", "evento informativo posterior")
    day = logs._now().date().isoformat()

    r = admin_client.get(f"/admin/logs?dia={day}&nivel=ERROR&q=prueba.vista")
    assert r.status_code == 200
    assert ref in r.text and "evento informativo posterior" not in r.text     # filtro por nivel
    r = admin_client.get(f"/admin/logs?dia={day}&q=prueba.vista")
    tabla = r.text[r.text.index("<tbody>"):]
    assert tabla.index("evento informativo posterior") < tabla.index("evento para la vista")  # reciente primero
    assert "Errores y críticos" in r.text and "Eventos por hora" in r.text                 # lectura del día

    d = admin_client.get(f"/admin/logs/descargar?dia={day}")
    assert d.status_code == 200 and f"intranet-xm-{day}.log" in d.headers["content-disposition"]
    assert admin_client.get("/admin/logs/descargar?dia=../../etc/passwd").status_code == 400
    assert client.get("/admin/logs", follow_redirects=False).status_code in (302, 303)  # solo admin


# --------------------------------------------------------------------------- #
# Privacidad: con varios destinatarios el correo sale en copia oculta
# --------------------------------------------------------------------------- #
def test_mail_recipients_hidden(app, monkeypatch):
    from email import message_from_string
    from types import SimpleNamespace
    from app.database import new_session
    from app.services import mailer

    cfg = {"smtp_user": "remitente@test.local", "smtp_password": "x", "smtp_from": "",
           "smtp_provider": "custom", "smtp_host": "smtp.test.local", "smtp_security": "starttls",
           "smtp_from_name": "Intranet XM ISA", "smtp_reply_to": "respuestas@test.local"}
    monkeypatch.setattr(mailer, "appsettings", SimpleNamespace(
        get=lambda k: cfg[k], get_int=lambda k: 587, get_bool=lambda k: True))
    monkeypatch.setattr(mailer, "resolve_candidates", lambda **kw: [("smtp.test.local", 587, "starttls")])
    sent = []
    monkeypatch.setattr(mailer, "_send_via", lambda host, port, sec, user, pwd, sender, rcpts, msg:
                        sent.append((rcpts, msg)))

    dest = ["uno@test.local", "dos@test.local", "tres@test.local"]
    with new_session() as s:
        log = mailer.send_email(s, "Prueba CCO", dest, "<p>hola</p>")
    rcpts, raw = sent[-1]
    msg = message_from_string(raw)
    assert rcpts == dest and log.status == "sent"                 # sale a todos (sobre SMTP)
    assert msg["To"] == "remitente@test.local"                    # pero nadie ve a los demás
    assert not any(d in raw for d in dest) and msg["Bcc"] is None

    with new_session() as s:
        mailer.send_email(s, "Prueba un destinatario", ["solo@test.local"], "<p>hola</p>")
    assert message_from_string(sent[-1][1])["To"] == "solo@test.local"


def test_daily_mail_test_button_only_to_admin(admin_client, admin_email, monkeypatch, tmp_path):
    from urllib.parse import unquote
    from sqlmodel import select
    from app.database import new_session
    from app.models import CalendarEvent, MailLog, User, today
    from app.services import mailer

    monkeypatch.setattr(mailer, "MAIL_DIR", tmp_path)
    with new_session() as s:
        u = User(email="destino.prueba@test.local", full_name="Destino")
        s.add(u)
        s.add(CalendarEvent(event_date=today(), title="Evento botón prueba"))
        s.commit()
        uid = u.id
    prev = None
    from app import appsettings
    prev = appsettings.get("mailing_daily_recipients")
    try:
        _set("mailing_daily_recipients", str(uid))
        r = admin_client.post("/admin/calendario/mailing-diario/probar", follow_redirects=False)
        assert r.status_code == 303 and "ok=" in r.headers["location"]
        assert "saldría a 1 destinatario" in unquote(r.headers["location"])
        with new_session() as s:
            last = s.exec(select(MailLog).order_by(MailLog.id.desc())).first()
        assert last.recipients == "destino.prueba@test.local"      # a los destinatarios configurados
        assert not last.subject.startswith("[PRUEBA]")
        _set("mailing_daily_recipients", "")
        r = admin_client.post("/admin/calendario/mailing-diario/probar", follow_redirects=False)
        assert "err=" in r.headers["location"]                      # sin destinatarios: no envía
    finally:
        _set("mailing_daily_recipients", prev)



# --------------------------------------------------------------------------- #
# Parte técnica según la matriz de permisos (no amarrada al rol en el código)
# --------------------------------------------------------------------------- #
def test_superadmin_role_boundaries(admin_client, super_client, capsys):
    from sqlmodel import select
    from app import appsettings
    from app.database import new_session
    from app.models import Role, User
    SUPER_EMAIL = "superadmin@test.local"

    # Permisos base del Administrador: sin Logs ni Configuración · Aplicación (403 y queda en el log).
    for method, path in [("get", "/admin/logs"), ("get", "/admin/logs/descargar?dia=2026-11-24"),
                         ("post", "/admin/configuracion")]:
        assert getattr(admin_client, method)(path, follow_redirects=False).status_code == 403, path
    assert "| AUTH-003 |" in capsys.readouterr().out
    assert "/admin/logs" not in admin_client.get("/admin/calendario").text      # menú sin Logs
    assert "/admin/logs" in super_client.get("/admin/calendario").text

    # Configuración: el Administrador base edita Correo e IA, pero no ve la card Aplicación.
    page = admin_client.get("/admin/configuracion").text
    assert "Guardar correo" in page and "Guardar inteligencia artificial" in page
    assert "Guardar aplicación" not in page and 'name="app_env"' not in page

    # Usuarios: el admin no puede tocar al Superadministrador ni asignar ese rol.
    with new_session() as s:
        impl = s.exec(select(User).where(User.email == SUPER_EMAIL)).first()
        target = User(email="rol.prueba@test.local", full_name="Rol prueba")
        s.add(target)
        s.commit()
        impl_id, target_id, hash_before = impl.id, target.id, impl.password_hash
    for action, data in [("reset", {"password": "OtraClave#2026x"}), ("rol", {"role": "colaborador"}),
                         ("toggle", {}), ("ia-toggle", {}), ("borrar", {})]:
        r = admin_client.post(f"/admin/usuarios/{impl_id}/{action}", data=data, follow_redirects=False)
        assert r.status_code == 403, action
    r = admin_client.post(f"/admin/usuarios/{target_id}/rol", data={"role": "superadmin"}, follow_redirects=False)
    assert r.status_code == 403                                               # nunca el nivel 1
    assert SUPER_EMAIL not in admin_client.get("/admin/usuarios").text           # ni lo ve en el listado
    with new_session() as s:
        impl = s.get(User, impl_id)
        assert impl.rol_id == Role.superadmin and impl.is_active and impl.password_hash == hash_before
        assert s.get(User, target_id).rol_id == Role.colaborador                   # nivel 1 no se asigna desde la UI



# --------------------------------------------------------------------------- #
# Jerarquía por niveles: 1 Superadministrador · 2 Administrador · 3 Colaborador
# --------------------------------------------------------------------------- #
def test_role_hierarchy_rules(app):
    from itertools import product
    from app import permisos
    from app.auth import nivel, puede_administrar, puede_asignar_rol, roles_asignables
    from app.database import new_session
    from app.models import Role, User
    with new_session() as s:
        permisos.load(s)

    roles = [Role.superadmin, Role.admin, Role.colaborador]
    users = {r: User(id=i + 1, email=f"{r.value}@t.local", rol_id=r) for i, r in enumerate(roles)}
    for a, o in product(roles, roles):                     # 1v1, 1v2, 1v3, 2v1, 2v2, 2v3, 3v1, 3v2, 3v3
        other = User(id=99, email="otro@t.local", rol_id=o)
        assert puede_administrar(users[a], other) == (nivel(a) <= nivel(o)), (a, o)   # mismo nivel o mayor
        assert puede_asignar_rol(users[a], o) == (nivel(o) >= nivel(a)), (a, o)            # rango = id
    for r in roles:
        assert not puede_administrar(users[r], users[r])   # nunca a sí mismo
    assert roles_asignables(users[Role.superadmin]) == [Role.superadmin, Role.admin, Role.colaborador]
    assert roles_asignables(users[Role.admin]) == [Role.admin, Role.colaborador]
    assert roles_asignables(users[Role.colaborador]) == [Role.colaborador]


def test_admin_manages_peers_but_not_self_or_superadmin(admin_client):
    from sqlmodel import select
    from app.database import new_session
    from app.models import Role, User
    with new_session() as s:
        other = User(email="otro.admin@test.local", full_name="Otro admin", rol_id=Role.admin)
        s.add(other)
        s.commit()
        other_id = other.id
        me = s.exec(select(User).where(User.email == "admin@test.local")).first().id
    for action in ("toggle", "ia-toggle", "borrar"):        # a sí mismo: nunca
        assert admin_client.post(f"/admin/usuarios/{me}/{action}", follow_redirects=False).status_code == 403
    # A otro Administrador (mismo nivel): sí.
    assert admin_client.post(f"/admin/usuarios/{other_id}/ia-toggle", follow_redirects=False).status_code == 303
    assert admin_client.post(f"/admin/usuarios/{other_id}/rol", data={"role": "colaborador"},
                             follow_redirects=False).status_code == 303
    assert admin_client.post(f"/admin/usuarios/{me}/rol", data={"role": "superadmin"},
                             follow_redirects=False).status_code == 403    # nunca hacia el nivel 1
    # Crear otro Administrador: sí; Superadministrador: no.
    assert "err=" not in admin_client.post("/admin/usuarios/crear", data={
        "email": "admin.nuevo@test.local", "full_name": "Admin nuevo", "password": "ClaveTest#2026", "role": "admin"},
        follow_redirects=False).headers["location"]
    assert admin_client.post("/admin/usuarios/crear", data={
        "email": "super.nuevo@test.local", "full_name": "S", "password": "ClaveTest#2026", "role": "superadmin"},
        follow_redirects=False).status_code == 403


def test_last_superadmin_protected():
    from app.auth import es_ultimo_superadmin
    from app.database import new_session
    from app.models import Role, User
    from sqlmodel import select
    with new_session() as s:
        impls = s.exec(select(User).where(User.rol_id == Role.superadmin, User.is_active == True)).all()  # noqa: E712
        assert len(impls) == 1 and es_ultimo_superadmin(s, impls[0])



# --------------------------------------------------------------------------- #
# Matriz de permisos por rol (Admin → Roles y permisos)
# --------------------------------------------------------------------------- #
_BASE = {"superadmin": 1, "admin": 2, "colaborador": 3}


def _rol_id(nombre):
    """Id de un rol: los base por su nombre corto; los creados por el inicio de su nombre."""
    if nombre in _BASE:
        return _BASE[nombre]
    from app import permisos
    buscado = nombre.replace("_", " ").lower()
    return next((rid for rid, r in permisos.roles().items() if r["nombre"].lower().startswith(buscado)), None)


def test_permission_matrix_applies_on_refresh(admin_client, super_client):
    from app import permisos
    colab = _rol_id("colaborador")
    base = sorted(permisos.de_rol(3))
    try:
        # "Todo" en Usuarios = ver, crear, editar, eliminar; Calendario solo ver.
        r = super_client.post(f"/admin/roles/{colab}/permisos", follow_redirects=False, data={
            "perm": ["admin_usuarios:ver", "admin_usuarios:crear", "admin_usuarios:editar",
                     "admin_usuarios:eliminar", "calendario:ver"]})
        assert r.status_code == 303
        assert permisos.de_rol(3) == {"admin_usuarios:ver", "admin_usuarios:crear",
                                                  "admin_usuarios:editar", "admin_usuarios:eliminar",
                                                  "calendario:ver"}
        # Editar implica ver; un permiso inexistente se descarta.
        super_client.post(f"/admin/roles/{colab}/permisos", data={"perm": ["admin_kb:editar", "hack:todo"]})
        assert permisos.de_rol(3) == {"admin_kb:editar", "admin_kb:ver"}
    finally:
        super_client.post(f"/admin/roles/{colab}/permisos", data={"perm": base})
    assert sorted(permisos.de_rol(3)) == base


def test_collaborator_menu_and_routes_follow_permissions(super_client, client):
    from app import permisos
    from app.auth import hash_password
    from app.database import new_session
    from app.models import User
    with new_session() as s:
        s.add(User(email="colab.permisos@test.local", full_name="Colab Permisos",
                   password_hash=hash_password("Prueba#Local2026"), rol_id=3))
        s.commit()
    assert client.post("/login", data={"email": "colab.permisos@test.local",
                                       "password": "Prueba#Local2026"}, follow_redirects=False).status_code == 303
    colab = _rol_id("colaborador")
    base = sorted(permisos.de_rol(3))
    try:
        home = client.get("/").text
        assert 'href="/asistente"' in home and 'href="/admin/usuarios"' not in home
        assert client.get("/admin/usuarios", follow_redirects=False).status_code == 403
        # Se le quita el asistente y se le da Usuarios (solo ver): con un refresh cambia.
        super_client.post(f"/admin/roles/{colab}/permisos",
                         data={"perm": ["calendario:ver", "notificaciones:ver", "admin_usuarios:ver"]})
        home = client.get("/").text
        assert 'href="/asistente"' not in home and 'href="/admin/usuarios"' in home
        assert client.get("/asistente", follow_redirects=False).status_code == 403
        assert client.get("/admin/usuarios").status_code == 200
        assert client.post("/admin/usuarios/crear", data={"email": "x@test.local", "password": "Prueba#Local2026"},
                           follow_redirects=False).status_code == 403          # solo ver: no crea
    finally:
        super_client.post(f"/admin/roles/{colab}/permisos", data={"perm": base})


def test_roles_no_escalation(admin_client, super_client):
    from app import permisos
    impl, adm, colab = _rol_id("superadmin"), _rol_id("admin"), _rol_id("colaborador")
    # Un admin no edita su propio rol, ni el del Superadministrador.
    for rid in (impl, adm):
        assert admin_client.post(f"/admin/roles/{rid}/permisos", data={"perm": []},
                                 follow_redirects=False).status_code == 403
    # Un admin no puede dar a colaborador un permiso que él no tiene (admin_logs:ver).
    base = sorted(permisos.de_rol(3))
    try:
        admin_client.post(f"/admin/roles/{colab}/permisos", data={"perm": base + ["admin_logs:ver"]})
        assert "admin_logs:ver" not in permisos.de_rol(3)
    finally:
        super_client.post(f"/admin/roles/{colab}/permisos", data={"perm": base})
    # Crear rol: nivel mayor al propio; se elimina si nadie lo usa.
    r = super_client.post("/admin/roles/crear", follow_redirects=False, data={
        "nombre": "Consulta",
        "perm": ["calendario:ver", "admin_usuarios:ver", "admin_usuarios:crear"]})   # en un solo paso
    assert "ok=" in r.headers["location"]
    assert permisos.de_rol(_rol_id("consulta")) == {"calendario:ver", "admin_usuarios:ver", "admin_usuarios:crear"}
    # Editar el rol creado: nombre, nivel y permisos en la misma acción.
    super_client.post(f"/admin/roles/{_rol_id('consulta')}/permisos",
                      data={"nombre": "Consulta general", "perm": ["calendario:ver"]})
    assert permisos.roles()[_rol_id("consulta")]["nombre"] == "Consulta general"
    assert permisos.nivel(_rol_id("consulta")) == permisos.roles()[_rol_id("consulta")]["id"] > 3              # rango = siguiente id
    assert permisos.de_rol(_rol_id("consulta")) == {"calendario:ver"}
    # Nombre repetido: no se crea.
    r = super_client.post("/admin/roles/crear", data={"nombre": "consulta general"},
                          follow_redirects=False)
    assert "err=" in r.headers["location"]
    assert super_client.post(f"/admin/roles/{_rol_id('consulta')}/borrar",
                            follow_redirects=False).status_code == 303
    assert _rol_id("consulta") is None
    assert super_client.get("/admin/roles").status_code == 200


def test_forms_hidden_follow_route_permissions(admin_client, super_client):
    from app import permisos
    rutas = dict(permisos.rutas_post())
    assert rutas["^/admin/usuarios/crear$"] == "admin_usuarios:crear"
    assert rutas["^/admin/kb/[^/]+/borrar$"] == "admin_kb:eliminar"
    assert rutas["^/admin/configuracion/ia$"] == "admin_ia_config:editar"            # por matriz, no por rol
    assert rutas["^/admin/configuracion/correo$"] == "admin_correo:editar"
    assert "^/admin/configuracion$" in admin_client.get("/admin/configuracion").text.replace("\\/", "/")   # Aplicación: negado al admin
    assert "^/admin/configuracion/ia$" not in super_client.get("/admin/configuracion").text.replace("\\/", "/")


def test_self_role_change_only_downwards(app, client):
    from sqlmodel import select
    from app.auth import hash_password
    from app.database import new_session
    from app.models import User
    with new_session() as s:
        me = User(email="baja.rol@test.local", full_name="Baja rol", rol_id=2,
                  password_hash=hash_password("Prueba#Local2026"))
        s.add(me)
        s.commit()
        me_id = me.id
    client.post("/login", data={"email": "baja.rol@test.local", "password": "Prueba#Local2026"})
    # Nunca hacia el nivel 1.
    assert client.post(f"/admin/usuarios/{me_id}/rol", data={"role": "superadmin"},
                       follow_redirects=False).status_code == 403
    # Hacia abajo sí: de Administrador (2) a Colaborador (3), y pierde Administración.
    r = client.post(f"/admin/usuarios/{me_id}/rol", data={"role": "colaborador"}, follow_redirects=False)
    assert r.status_code == 303
    with new_session() as s:
        assert s.get(User, me_id).rol_id == 3
    assert client.get("/admin/usuarios", follow_redirects=False).status_code == 403


def test_last_superadmin_cannot_downgrade_self(super_client):
    from sqlmodel import select
    from app.database import new_session
    from app.models import User
    with new_session() as s:
        impl = s.exec(select(User).where(User.email == "superadmin@test.local")).first()
    r = super_client.post(f"/admin/usuarios/{impl.id}/rol", data={"role": "admin"}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    with new_session() as s:
        assert s.get(User, impl.id).rol_id == 1


def test_menu_sections_order_and_user_identity(super_client, client):
    html = super_client.get("/").text
    # Encabezado tipo CRM: nombre completo y rol junto al avatar.
    assert "Superadministrador de prueba" in html and '<span class="user-role">Superadministrador</span>' in html
    assert "Hola, Superadministrador de prueba" in html                       # saludo inclusivo, nombre completo
    # Tres secciones en orden y, dentro de Administración, el orden de dependencia.
    nav = html[html.index('class="nav-group"'):html.index('class="logout-row"')]
    assert nav.index(">Administración<") < nav.index(">Control<") < nav.index(">Operación<")
    rutas = ["/admin/configuracion", "/admin/roles", "/admin/usuarios", "/admin/kb", "/admin/calendario"]
    pos = [nav.index(f'href="{r}"') for r in rutas]
    assert pos == sorted(pos)
    # Inicio: los accesos siguen la misma jerarquía que el menú.
    accesos = html[html.index(">Accesos<"):]
    assert accesos.index(">Administración<") < accesos.index(">Control<") < accesos.index(">Operación<")



# --------------------------------------------------------------------------- #
# IA: configuración en Administración y tablero de consumo en Control
# --------------------------------------------------------------------------- #
def test_ai_dashboard_metrics_and_config_split(admin_client, super_client):
    from app.database import new_session
    from app.models import AIUsage, now
    from app.services import ai_metrics
    with new_session() as s:
        s.add(AIUsage(user_id=1, feature="chat", model="gpt-4o-mini", total_tokens=1200, created_at=now()))
        s.add(AIUsage(user_id=1, feature="risk", model="gpt-4o-mini", total_tokens=800, created_at=now()))
        s.commit()
        r = ai_metrics.resumen(s)
    assert r["kpi"]["tokens_mes"] >= 2000 and r["kpi"]["tokens_hoy"] >= 2000
    assert len(r["serie"]) == 30 and r["serie"][-1]["tokens"] >= 2000
    assert {x["nombre"] for x in r["por_seccion"]} >= {"Chat del asistente", "Mejorar riesgo"}
    assert len(r["top_usuarios"]) <= 10
    assert "api_key" not in str(r["proveedor"])                               # nunca expone la llave
    page = admin_client.get("/admin/ia").text
    assert 'id="ia-trend"' in page and "Usuarios con IA este mes" in page    # tablero, no formulario
    assert 'name="api_key"' not in page
    assert 'name="api_key"' in admin_client.get("/admin/configuracion").text       # el admin base edita IA
    assert 'name="api_key"' in super_client.get("/admin/configuracion").text


def test_clear_ai_key_keeps_config_valid(super_client):
    from app import appsettings
    from app.database import new_session
    from app.models import Setting
    prev = appsettings.get("ai_api_key")
    try:
        r = super_client.post("/admin/configuracion/ia/quitar-llave", follow_redirects=False)
        assert r.status_code == 303
        with new_session() as s:
            row = s.get(Setting, "ai_api_key")
            assert row is not None and row.value == ""                        # la fila sigue (antes se borraba)
            appsettings.load(s)                                               # la configuración sigue válida
        assert appsettings.get("ai_api_key") == ""
    finally:
        with new_session() as s:
            row = s.get(Setting, "ai_api_key"); row.value = prev; s.add(row); s.commit(); appsettings.load(s)



# --------------------------------------------------------------------------- #
# Política de contraseñas: 8+ caracteres, mayúscula, minúscula, número y especial
# --------------------------------------------------------------------------- #
def test_password_policy_rules():
    from app.auth import validate_password, password_faltantes
    assert validate_password("ClaveTest#2026") is None
    casos = {"pruebas#2026": "mayúscula", "PRUEBAS#2026": "minúscula", "Pruebas#": "número",
             "Pruebas2026": "especial", "Pr#1a": "8 caracteres", "Clave 2026a": "especial"}
    for pw, falta in casos.items():
        err = validate_password(pw)
        assert err and falta in err.lower(), (pw, err)
    assert len(password_faltantes("")) == 5


def test_password_policy_enforced_and_shown(admin_client, super_client):
    r = admin_client.post("/admin/usuarios/crear", data={"email": "debil@test.local", "full_name": "Débil",
                          "password": "pruebas2026"}, follow_redirects=False)
    assert r.status_code == 422 and "no cumple" in r.text
    assert 'value="debil@test.local"' in r.text and 'value="Débil"' in r.text          # conserva lo escrito
    assert "pruebas2026" not in r.text                                                  # nunca reimprime la clave
    assert "debil@test.local" not in admin_client.get("/admin/usuarios").text
    r = admin_client.post("/admin/usuarios/crear", data={"email": "fuerte@test.local", "full_name": "Fuerte",
                          "password": "ClaveTest#2026"}, follow_redirects=False)
    assert "err=" not in r.headers["location"]
    page = super_client.get("/perfil").text
    assert "data-password" in page and "data-password-confirm" in page and "PULSE_PASS_RULES" in page



def test_collaborator_with_user_permission_creates_same_level_or_lower(super_client, client):
    from app import permisos
    from app.auth import hash_password
    from app.database import new_session
    from app.models import User
    colab = _rol_id("colaborador")
    base = sorted(permisos.de_rol(3))
    with new_session() as s:
        s.add(User(email="colab.crea@test.local", full_name="Colab crea", rol_id=3,
                   password_hash=hash_password("ClaveTest#2026")))
        s.commit()
    try:
        super_client.post(f"/admin/roles/{colab}/permisos",
                          data={"perm": base + ["admin_usuarios:ver", "admin_usuarios:crear"]})
        client.post("/login", data={"email": "colab.crea@test.local", "password": "ClaveTest#2026"})
        crear = lambda email, role: client.post("/admin/usuarios/crear", data={
            "email": email, "full_name": "Hijo", "password": "ClaveTest#2026", "role": role}, follow_redirects=False)
        assert "err=" not in crear("colab.hijo@test.local", "colaborador").headers["location"]   # 3: sí
        assert crear("admin.hijo@test.local", "admin").status_code == 403                       # 2: no
        assert crear("super.hijo@test.local", "superadmin").status_code == 403                  # 1: no
    finally:
        super_client.post(f"/admin/roles/{colab}/permisos", data={"perm": base})


def test_operative_role_only_from_users(super_client):
    from sqlmodel import select
    from app.database import new_session
    from app.models import User
    with new_session() as s:
        antes = s.exec(select(User).where(User.email == "superadmin@test.local")).first().operative_role
    super_client.post("/perfil", data={"full_name": "Superadministrador de prueba", "operative_role": "facilitador"})
    with new_session() as s:
        assert s.exec(select(User).where(User.email == "superadmin@test.local")).first().operative_role == antes
    assert 'name="operative_role"' not in super_client.get("/perfil").text


# --------------------------------------------------------------------------- #
# Borrado lógico de usuarios y confirmaciones
# --------------------------------------------------------------------------- #
def test_user_soft_delete_and_restore(admin_client, super_client, client):
    from sqlmodel import select
    from app.auth import hash_password
    from app.database import new_session
    from app.models import AIUsage, User, now
    with new_session() as s:
        u = User(email="borrar.logico@test.local", full_name="Borrar Lógico",
                 password_hash=hash_password("ClaveTest#2026"))
        s.add(u); s.commit(); uid = u.id
        s.add(AIUsage(user_id=uid, feature="chat", model="m", total_tokens=500, created_at=now())); s.commit()
    r = admin_client.post(f"/admin/usuarios/{uid}/borrar", follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    with new_session() as s:
        u = s.get(User, uid)
        assert u is not None and u.deleted_at is not None and not u.is_active           # no se borra el registro
        assert s.exec(select(AIUsage).where(AIUsage.user_id == uid)).first() is not None  # conserva su consumo
    assert "borrar.logico@test.local" not in admin_client.get("/admin/usuarios").text
    # Ver y restaurar eliminados: exclusivo del Superadministrador. El Administrador
    # (aunque tenga el permiso Eliminar) no ve la pestaña ni puede restaurar.
    vista_admin = admin_client.get("/admin/usuarios?eliminados=1").text
    assert "borrar.logico@test.local" not in vista_admin and "Eliminados (" not in vista_admin
    assert admin_client.post("/admin/usuarios/restaurar", data={"ids": [str(uid)]},
                             follow_redirects=False).status_code == 403
    # El Superadministrador sí los ve.
    assert "borrar.logico@test.local" in super_client.get("/admin/usuarios?eliminados=1").text
    assert client.post("/login", data={"email": "borrar.logico@test.local", "password": "ClaveTest#2026"},
                       follow_redirects=False).status_code != 303                         # no ingresa
    r = admin_client.post("/admin/usuarios/crear", data={"email": "borrar.logico@test.local", "full_name": "X",
                          "password": "ClaveTest#2026"}, follow_redirects=False)
    assert r.status_code == 422 and "usuario eliminado" in r.text
    super_client.post("/admin/usuarios/restaurar", data={"ids": [str(uid)]})      # restaurar en lote
    with new_session() as s:
        u = s.get(User, uid)
        assert u.deleted_at is None and not u.is_active                                   # vuelve inactivo


def test_destructive_actions_require_confirmation(admin_client, super_client):
    import re
    paginas = {"/admin/usuarios": admin_client, "/admin/kb": admin_client, "/admin/roles": super_client,
               "/admin/usuarios?eliminados=1": super_client}
    for ruta, c in paginas.items():
        html = c.get(ruta).text
        for form in re.findall(r"<form[^>]*/(?:borrar|restaurar)\"[^>]*>", html, flags=re.S):
            assert "data-confirm=" in form, (ruta, form)
    assert 'onsubmit="return confirm' not in admin_client.get("/admin/kb").text


def test_panel_and_logs_are_matrix_permissions(admin_client, super_client):
    from app import permisos
    adm = _rol_id("admin")
    base = sorted(permisos.de_rol(2))
    assert "admin_panel:ver" in base and "admin_logs:ver" not in base           # como funcionaba antes
    assert admin_client.get("/admin/logs", follow_redirects=False).status_code == 403
    try:
        nuevos = [p for p in base if p != "admin_panel:ver"] + ["admin_logs:ver"]
        super_client.post(f"/admin/roles/{adm}/permisos", data={"perm": nuevos})
        assert admin_client.get("/admin/logs").status_code == 200                # se le dio Logs
        assert admin_client.get("/admin", follow_redirects=False).status_code == 403   # se le quitó el Panel
        menu = admin_client.get("/admin/usuarios").text
        assert 'href="/admin/logs"' in menu and 'href="/admin"' not in menu
    finally:
        super_client.post(f"/admin/roles/{adm}/permisos", data={"perm": base})



def test_base_roles_are_protected(super_client):
    from app import permisos
    for code in ("superadmin", "admin", "colaborador"):
        r = super_client.post(f"/admin/roles/{_rol_id(code)}/borrar", follow_redirects=False)
        assert r.status_code in (303, 403), code
        assert _rol_id(code) in permisos.roles(), code                          # nunca se eliminan
    # El Superadministrador no se edita ni se renombra.
    assert super_client.post(f"/admin/roles/{_rol_id('superadmin')}/permisos",
                             data={"nombre": "Otro", "perm": []}, follow_redirects=False).status_code == 403
    assert permisos.roles()[1]["nombre"] == "Superadministrador"
    # Un rol base no cambia de nombre ni de nivel aunque se envíen.
    super_client.post(f"/admin/roles/{_rol_id('colaborador')}/permisos",
                      data={"nombre": "Cambiado", "perm": sorted(permisos.de_rol(3))})
    assert permisos.roles()[3]["nombre"] == "Colaborador" and permisos.nivel(3) == 3



def test_logs_summary_follows_filters(monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone, date
    from app import logs
    monkeypatch.setattr(logs, "LOG_DIR", tmp_path)
    monkeypatch.setattr(logs, "_state", {"day": None, "fh": None})
    co = timezone(timedelta(hours=-5))
    for h, lv, code in [(8, "INFO", "SYS-001"), (9, "ERROR", "MAIL-003"), (9, "ERROR", "MAIL-003"), (15, "WARN", "AUTH-001")]:
        monkeypatch.setattr(logs, "_now", lambda h=h: datetime(2026, 11, 24, h, 0, 0, tzinfo=co))
        logs.event(lv, "prueba", code, f"evento {code}")
    r = logs.resumen(date(2026, 11, 24))
    assert r["total"] == 4 and r["por_nivel"]["ERROR"] == 2 and r["por_hora"][9] == 2
    assert r["codigos"][0]["code"] == "MAIL-003" and r["codigos"][0]["accion"]
    assert r["ultimo_error"]["code"] == "MAIL-003"
    f = logs.resumen(date(2026, 11, 24), levels={"WARN"})
    assert f["total"] == 1 and f["ultimo_error"] is None                       # responde a los filtros
    assert logs.resumen(date(2026, 11, 24), text="auth-001")["total"] == 1


def test_manual_mailing_all_but_one(admin_client, monkeypatch, tmp_path):
    from sqlmodel import select
    from app.database import new_session
    from app.models import MailLog, User
    from app.services import mailer
    monkeypatch.setattr(mailer, "MAIL_DIR", tmp_path)
    with new_session() as s:
        us = [User(email=f"todos.{i}@test.local", full_name=f"Todos {i}") for i in range(3)]
        s.add_all(us); s.commit()
        ids = [u.id for u in us]
    # "Todos" marca la lista y se desmarca a una persona: se envía solo a los marcados.
    r = admin_client.post("/admin/calendario/mailing", follow_redirects=False, data={
        "recipient_ids": [str(ids[0]), str(ids[1])], "start": "2026-11-01", "end": "2026-11-30",
        "fmt": "html", "subject": "Prueba todos menos uno"})
    assert r.status_code == 303
    with new_session() as s:
        last = s.exec(select(MailLog).order_by(MailLog.id.desc())).first()
    dest = {e.strip() for e in last.recipients.split(",")}
    assert {"todos.0@test.local", "todos.1@test.local"} <= dest and "todos.2@test.local" not in dest
    html = admin_client.get("/admin/calendario").text
    assert '<input type="checkbox" id="mail-todos">' in html                     # "Todos" solo marca la lista



def test_superadmin_creates_superadmin_admin_cannot(super_client, admin_client):
    from sqlmodel import select
    from app.database import new_session
    from app.models import User
    r = super_client.post("/admin/usuarios/crear", follow_redirects=False, data={
        "email": "otro.super@test.local", "full_name": "Otro Super", "password": "ClaveTest#2026", "role": "superadmin"})
    assert "err=" not in r.headers["location"]
    with new_session() as s:
        assert s.exec(select(User).where(User.email == "otro.super@test.local")).first().rol_id == 1
    assert admin_client.post("/admin/usuarios/crear", follow_redirects=False, data={
        "email": "no.super@test.local", "full_name": "No", "password": "ClaveTest#2026", "role": "superadmin"}).status_code == 403
    import re as _re
    opcion_super = _re.compile(r'<option value="1"[^>]*>Superadministrador</option>')
    assert opcion_super.search(super_client.get("/admin/usuarios").text)             # opción visible para el 1
    assert not opcion_super.search(admin_client.get("/admin/usuarios").text)         # y no para el 2



def test_create_user_duplicate_keeps_data(admin_client):
    datos = {"email": "duplicado@test.local", "full_name": "Duplicado Uno", "password": "ClaveTest#2026"}
    assert admin_client.post("/admin/usuarios/crear", data=datos, follow_redirects=False).status_code == 303
    r = admin_client.post("/admin/usuarios/crear", data={**datos, "full_name": "Duplicado Dos"}, follow_redirects=False)
    assert r.status_code == 422 and "Ya hay un usuario registrado con el correo duplicado@test.local" in r.text
    assert 'value="Duplicado Dos"' in r.text
    r = admin_client.post("/admin/usuarios/crear", data={"email": "", "full_name": "", "password": ""}, follow_redirects=False)
    assert r.status_code == 422 and "El nombre es obligatorio" in r.text and "correo válido" in r.text


def test_provider_change_requires_new_secret(super_client):
    from app import appsettings
    from app.database import new_session
    from app.models import Setting

    def poner(k, v):
        with new_session() as s:
            row = s.get(Setting, k); row.value = v; s.add(row); s.commit(); appsettings.load(s)

    prev = {k: appsettings.get(k) for k in ("ai_api_key", "ai_base_url", "smtp_provider", "smtp_password")}
    try:
        poner("ai_api_key", "llave-de-prueba"); poner("ai_base_url", "")
        r = super_client.post("/admin/configuracion/ia", follow_redirects=False, data={
            "base_url": "https://api.groq.com/openai/v1", "model": "m", "embedding_model": "e"})
        assert "err=" in r.headers["location"] and appsettings.get("ai_base_url") == ""     # no cambió
        poner("smtp_provider", "gmail"); poner("smtp_password", "clave-prueba")
        r = super_client.post("/admin/configuracion/correo", follow_redirects=False, data={
            "smtp_provider": "titan", "smtp_user": "otra@dominio.com"})
        assert "err=" in r.headers["location"] and appsettings.get("smtp_provider") == "gmail"
        page = super_client.get("/admin/configuracion").text
        assert "PULSE_SMTP" in page and "smtp.titan.email" in page                         # datos por proveedor
    finally:
        for k, v in prev.items():
            poner(k, v)


def test_soft_delete_events_and_documents(admin_client, super_client):
    from datetime import date
    from app.database import new_session
    from app.models import CalendarEvent, KBChunk, KBDocument
    from app.services import ai
    with new_session() as s:
        e1 = CalendarEvent(event_date=date(2026, 1, 10), title="Hito viejo")
        e2 = CalendarEvent(event_date=date(2026, 12, 20), title="Hito nuevo")
        doc = KBDocument(title="Doc eliminable")
        s.add_all([e1, e2, doc]); s.commit()
        s.add(KBChunk(document_id=doc.id, ordinal=0, content="zanahoriaunica procedimiento", embedding=""))
        s.commit()
        eid, did = e1.id, doc.id
    page = admin_client.get("/admin/calendario").text
    assert page.index("Hito nuevo") < page.index("Hito viejo")                       # más reciente primero
    # Eliminar hito: sale del calendario pero el registro se conserva.
    assert admin_client.post(f"/admin/calendario/{eid}/borrar", follow_redirects=False).status_code == 303
    with new_session() as s:
        assert s.get(CalendarEvent, eid).deleted_at is not None
    assert "Hito viejo" not in admin_client.get("/calendario?year=2026&month=1").text
    # Eliminar documento: el asistente deja de encontrarlo.
    with new_session() as s:
        assert ai.retrieve_with_sources(s, "zanahoriaunica")[0]
    admin_client.post(f"/admin/kb/{did}/borrar")
    with new_session() as s:
        assert s.get(KBDocument, did).deleted_at is not None
        assert not ai.retrieve_with_sources(s, "zanahoriaunica")[0]
    # Restaurar: solo el Superadministrador (aunque el Administrador tenga Eliminar).
    assert admin_client.post("/admin/kb/restaurar", data={"ids": [str(did)]}, follow_redirects=False).status_code == 403
    assert "Eliminados (" not in admin_client.get("/admin/kb").text
    super_client.post("/admin/kb/restaurar", data={"ids": [str(did)]})
    super_client.post("/admin/calendario/restaurar", data={"ids": [str(eid)]})
    with new_session() as s:
        assert s.get(KBDocument, did).deleted_at is None and s.get(CalendarEvent, eid).deleted_at is None
        assert ai.retrieve_with_sources(s, "zanahoriaunica")[0]


def test_operational_panel(admin_client):
    from app.database import new_session
    from app.models import CalendarEvent, today
    with new_session() as s:
        s.add(CalendarEvent(event_date=today(), title="Hito del panel")); s.commit()
    r = admin_client.get("/admin")
    assert r.status_code == 200
    for txt in ("Panel operativo", "Conectados ahora", "Activos hoy", "Actividad por día", "Correo diario",
                "Errores de hoy", "Hito del panel", "Base de conocimiento"):
        assert txt in r.text, txt
    assert "Sin ingresar hace más de 30 días" not in r.text
    # El administrador que hizo la petición aparece activo y en línea.
    assert "En línea" in r.text
    assert "Consumo de IA en valor" not in r.text                                    # ya no duplica el tablero de IA


def test_user_import_rejects_invalid_files(admin_client):
    from urllib.parse import unquote
    from app.services.user_import import limites
    MAX_BYTES = limites()[0]                                                     # desde settings
    casos = {
        ("notas.pdf", b"%PDF-1.4 ...", "application/pdf"): ".csv o .xlsx",
        ("falso.xlsx", b"MZ\x90\x00 ejecutable", "application/octet-stream"): "no es un Excel",
        ("sin_cols.csv", "nombre,telefono\nAna,123\n".encode(), "text/csv"): "faltan columnas",
        ("binario.csv", b"\x00\x01\x02\x03" * 50, "text/csv"): "no es un CSV",
        ("vacio.csv", b"email,full_name,role,operative_role,password\n", "text/csv"): "no tiene filas",
        ("grande.csv", b"email,full_name,role,operative_role,password\n" + b"x" * (MAX_BYTES + 10), "text/csv"): "supera",
    }
    for (nombre, contenido, mime), esperado in casos.items():
        r = admin_client.post("/admin/usuarios/importar", files={"file": (nombre, contenido, mime)},
                              follow_redirects=False)
        msg = unquote(r.headers["location"])
        assert "err=" in r.headers["location"] and esperado in msg, (nombre, msg)
    ok = "email,full_name,role,operative_role,password\nimport.ok@test.local,Import OK,colaborador,gestor,ClaveTest#2026\n"
    r = admin_client.post("/admin/usuarios/importar", files={"file": ("bien.csv", ok, "text/csv")}, follow_redirects=False)
    assert "1 usuario(s) creado(s)" in unquote(r.headers["location"])



def test_login_logged_and_counted(app, client):
    from app import logs
    antes = len(logs.eventos("AUTH-005", 1))
    client.post("/login", data={"email": "admin@test.local", "password": "Prueba#Local2026"})
    assert len(logs.eventos("AUTH-005", 1)) == antes + 1


def test_daily_mail_runs_once_per_day(app):
    from sqlmodel import select
    from app.database import new_session
    from app.models import Ejecucion
    from app.services.scheduler import reservar_ejecucion
    with new_session() as s:
        assert reservar_ejecucion(s, "prueba_unica") is True                    # primera instancia: ejecuta
    with new_session() as s:
        assert reservar_ejecucion(s, "prueba_unica") is False                   # otra réplica / reinicio: no
        assert len(s.exec(select(Ejecucion).where(Ejecucion.eje_tarea == "prueba_unica")).all()) == 1


def test_token_cap_per_user(super_client, client):
    """Un solo tope mensual, igual para cada usuario (Configuración → IA)."""
    from app import appsettings
    from app.auth import hash_password
    from app.database import new_session
    from app.models import AIUsage, Setting, User, now
    with new_session() as s:
        u = User(email="tope.usuario@test.local", full_name="Tope", rol_id=3,
                 password_hash=hash_password("ClaveTest#2026"))
        s.add(u); s.commit()
        s.add(AIUsage(user_id=u.id, feature="chat", model="m", total_tokens=600, created_at=now())); s.commit()
    prev = appsettings.get("ai_monthly_token_limit")
    try:
        super_client.post("/admin/configuracion/ia", data={"base_url": appsettings.get("ai_base_url"),
                          "model": "m", "embedding_model": "e", "ai_monthly_token_limit": "500"})
        client.post("/login", data={"email": "tope.usuario@test.local", "password": "ClaveTest#2026"})
        r = client.post("/asistente/stream", data={"message": "hola", "mode": "ask"})
        assert "tope mensual" in r.text and "Se renueva el" in r.text            # 600 >= 500
        from sqlmodel import select as _sel
        from app.models import Notification
        with new_session() as s2:                                                # aviso aunque no hubo "cruce"
            assert s2.exec(_sel(Notification).where(Notification.title == "Tope llegó a su tope mensual de tokens")).first()
        assert "tope_tokens" not in super_client.get("/admin/roles").text      # ya no hay tope por rol
    finally:
        with new_session() as s:
            st = s.get(Setting, "ai_monthly_token_limit"); st.value = prev; s.add(st); s.commit()
            appsettings.load(s)


def test_falla_proveedor_ia_alerta(admin_client):
    """Sin saldo / llave inválida: se clasifica, se avisa en la campana y el
    usuario recibe un mensaje claro (el sistema no se cae)."""
    from sqlmodel import select
    from app.database import new_session
    from app.models import Notification
    from app.services import ai

    class Falla(Exception):
        def __init__(self, msg, status_code):
            super().__init__(msg); self.status_code = status_code
    assert ai.tipo_falla(Falla("You exceeded your current quota (insufficient_quota)", 429)) == "cuota"
    assert ai.tipo_falla(Falla("Incorrect API key provided", 401)) == "llave"
    assert ai.tipo_falla(ConnectionError("timeout")) == "saturado"
    assert ai.tipo_falla(Falla("This model is currently experiencing high demand", 503)) == "saturado"
    assert ai.tipo_falla(ConnectionError("Connection refused")) == "caida"
    assert "(Referencia: abc123)" in ai.reportar_falla(Falla("x", 503), "prueba", "abc123")
    msg = ai.reportar_falla(Falla("insufficient_quota", 429), "prueba")
    assert "límite de uso" in msg
    with new_session() as s:
        n = s.exec(select(Notification).where(Notification.title.contains("sin saldo"))).all()
    assert n and all(x.link == "/admin/configuracion#ia" for x in n)
    ai.reportar_falla(Falla("insufficient_quota", 429), "prueba")            # deduplicada (6 h)
    with new_session() as s:
        assert len(s.exec(select(Notification).where(Notification.title.contains("sin saldo"))).all()) == len(n)


def test_alerts_in_bell(admin_client, monkeypatch):
    from sqlmodel import select
    from app import appsettings
    from app.database import new_session
    from app.models import AIUsage, Notification, User, now
    from app.services import alertas, ai
    with new_session() as s:
        # Error de correo → alerta a quienes ven el Panel (admin y superadmin), no al colaborador.
        n = alertas.alertar(s, "correo_error", "detalle de prueba", titulo="Alerta de prueba correo")
        assert n >= 2
        dest = {u.email for u in alertas.destinatarios(s)}
        assert "admin@test.local" in dest and "superadmin@test.local" in dest
        # Deduplicación: el mismo aviso no se repite en la ventana.
        assert alertas.alertar(s, "correo_error", "otra vez", titulo="Alerta de prueba correo") == 0
    assert "Alerta de prueba correo" in admin_client.get("/notificaciones").text
    # Cruzar la alerta de gasto avisa una sola vez.
    with new_session() as s:
        u = User(email="gasto@test.local", full_name="Gasto Alto"); s.add(u); s.commit(); uid = u.id
    monkeypatch.setattr(appsettings, "get_float", lambda k: 1.0 if k == "ai_monthly_cost_alert_cop" else
                        {"ai_price_per_1m_usd": 1000.0, "ai_usd_to_cop": 4000.0}.get(k, 0.0))
    with new_session() as s:
        s.add(AIUsage(user_id=uid, total_tokens=1000, created_at=now())); s.commit()
        ai._revisar_umbrales(s, uid, 1000)
        titulos = [n.title for n in s.exec(select(Notification)).all()]
    assert any("Gasto Alto superó la alerta de gasto" in t for t in titulos)


def test_csrf_protection(app, admin_client):
    import re
    from starlette.testclient import TestClient
    c = TestClient(app)                                          # cliente SIN token CSRF
    assert c.post("/login", data={"email": "admin@test.local", "password": "Prueba#Local2026"},
                  follow_redirects=False).status_code == 403
    # Con el token del formulario (campo oculto) sí entra.
    page = c.get("/login").text
    tk = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    r = c.post("/login", data={"email": "admin@test.local", "password": "Prueba#Local2026", "csrf_token": tk},
               follow_redirects=False)
    assert r.status_code == 303
    # Sesión iniciada pero sin token: cualquier cambio se rechaza.
    assert c.post("/admin/usuarios/crear", data={"email": "x@t.local"}, follow_redirects=False).status_code == 403
    # Token correcto pero desde otro sitio (Origin distinto): también 403.
    assert c.post("/admin/kb/sugerencia", data={"text": "x", "csrf_token": tk},
                  headers={"Origin": "https://sitio-malo.com"}, follow_redirects=False).status_code == 403
    # Multipart (subida de archivo) con el token en el formulario: pasa el filtro.
    r = c.post("/admin/usuarios/importar", data={"csrf_token": tk},
               files={"file": ("a.pdf", b"%PDF", "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303                                  # llegó a la ruta (rechazo por tipo, no por CSRF)
    assert 'name="csrf-token"' in admin_client.get("/").text


def test_config_audit_trail(super_client):
    from sqlmodel import select
    from app import appsettings
    from app.database import new_session
    from app.models import AuditoriaConfig, Setting
    prev = appsettings.get("mailing_subject")
    try:
        # El asunto del correo diario se guarda en Calendario y mailing (no en Aplicación).
        super_client.post("/admin/configuracion/correo-diario",
                          data={"mailing_subject": "Asunto auditado", "recipient_ids": []})
        with new_session() as s:
            a = s.exec(select(AuditoriaConfig).where(AuditoriaConfig.aud_clave == "mailing_subject")
                       .order_by(AuditoriaConfig.aud_id.desc())).first()
            assert a.aud_anterior == prev and a.aud_nuevo == "Asunto auditado" and a.aud_origen == "pantalla"
            assert a.aud_usuario_id is not None
        # Un secreto nunca queda en el historial.
        super_client.post("/admin/configuracion/ia", data={"api_key": "sk-secreto-prueba", "base_url": "",
                          "model": "m", "embedding_model": "e", "price_per_1m_usd": "1", "usd_to_cop": "4000",
                          "monthly_cost_alert_cop": "0"})
        with new_session() as s:
            vals = [x.aud_nuevo for x in s.exec(select(AuditoriaConfig).where(AuditoriaConfig.aud_clave == "ai_api_key")).all()]
            assert vals and all("sk-secreto" not in (v or "") for v in vals)
        # Cambio por SQL directo: lo detecta la sincronización y lo registra como "base de datos".
        with new_session() as s:
            row = s.get(Setting, "mailing_subject"); row.value = "Asunto por SQL"; s.add(row); s.commit()
            appsettings.sync(s)
            a = s.exec(select(AuditoriaConfig).where(AuditoriaConfig.aud_clave == "mailing_subject")
                       .order_by(AuditoriaConfig.aud_id.desc())).first()
            assert a.aud_nuevo == "Asunto por SQL" and a.aud_origen == "base de datos"
        page = super_client.get("/admin/configuracion").text
        assert "Historial de cambios" in page and "Asunto por SQL" in page and "sk-secreto" not in page
    finally:
        with new_session() as s:
            row = s.get(Setting, "mailing_subject"); row.value = prev; s.add(row)
            row = s.get(Setting, "ai_api_key"); row.value = ""; s.add(row); s.commit(); appsettings.load(s)


def test_kb_original_file_reindex_and_links(admin_client):
    import io
    from docx import Document
    from sqlmodel import select
    from app.database import new_session
    from app.models import KBArchivo, KBChunk, KBDocument
    # Word con un hipervínculo real
    d = Document()
    p = d.add_paragraph("Plantilla del IEP: ")
    part = d.part
    rid = part.relate_to("https://ejemplo.local/plantilla-iep", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True)
    from docx.oxml.shared import OxmlElement, qn
    h = OxmlElement("w:hyperlink"); h.set(qn("r:id"), rid)
    r = OxmlElement("w:r"); t = OxmlElement("w:t"); t.text = "aquí"; r.append(t); h.append(r); p._p.append(h)
    buf = io.BytesIO(); d.save(buf); raw = buf.getvalue()
    r = admin_client.post("/admin/kb/subir", data={"title": "Doc IEP original"},
                          files={"file": ("iep.docx", raw, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
                          follow_redirects=False)
    assert r.status_code == 303
    with new_session() as s:
        doc = s.exec(select(KBDocument).where(KBDocument.title == "Doc IEP original")).first()
        assert s.exec(select(KBArchivo).where(KBArchivo.arc_documento == doc.id)).first().arc_tamano == len(raw)
        # Se "pierden" los enlaces del texto guardado (como pasó en QA)…
        for c in s.exec(select(KBChunk).where(KBChunk.document_id == doc.id)).all():
            c.content = c.content.replace("https://ejemplo.local/plantilla-iep", ""); s.add(c)
        s.commit(); did = doc.id
    # …y Reindexar los recupera leyendo el original.
    r = admin_client.post(f"/admin/kb/{did}/reindexar", follow_redirects=False)
    assert "archivo original" in __import__("urllib.parse").parse.unquote(r.headers["location"])
    with new_session() as s:
        assert any("plantilla-iep" in c.content for c in s.exec(select(KBChunk).where(KBChunk.document_id == did)).all())
    dl = admin_client.get(f"/admin/kb/{did}/original")
    assert dl.status_code == 200 and dl.content == raw


def test_pdf_links_extracted():
    import fitz
    from app.services.documents import extract_pdf
    doc = fitz.open(); page = doc.new_page()
    page.insert_text((72, 72), "Ver la plantilla del IEP en este enlace")
    page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(72, 60, 300, 80), "uri": "https://ejemplo.local/iep.pdf"})
    texto = extract_pdf(doc.tobytes())
    assert "plantilla del IEP" in texto and "https://ejemplo.local/iep.pdf" in texto


def test_config_ubicacion_tope_asunto_entorno(super_client):
    """El tope de tokens va en la card de IA, el asunto en el correo diario y el
    entorno ofrece Local / Calidad / Producción."""
    from app import appsettings
    prev_tope, prev_env = appsettings.get("ai_monthly_token_limit"), appsettings.get("app_env")
    try:
        page = super_client.get("/admin/configuracion").text
        assert "Calidad (QA)" in page and "Producción" in page and "Local (equipo" in page
        assert 'name="mailing_subject"' in page and 'id="correo-diario"' in page     # Configuración → Correo diario
        cal = super_client.get("/admin/calendario").text
        assert 'name="mailing_subject"' not in cal and "Configurar correo diario" in cal and "Enviar correo diario" in cal
        # Aplicación ya no cambia el tope aunque llegue en el formulario.
        super_client.post("/admin/configuracion", data={"app_name": appsettings.get("app_name"),
                          "app_env": prev_env, "smtp_provider": appsettings.get("smtp_provider"),
                          "ai_monthly_token_limit": "123"})
        assert appsettings.get("ai_monthly_token_limit") == prev_tope
        super_client.post("/admin/configuracion/ia", data={"base_url": appsettings.get("ai_base_url"),
                          "model": "m", "embedding_model": "e", "ai_monthly_token_limit": "150000"})
        assert appsettings.get_int("ai_monthly_token_limit") == 150000
        super_client.post("/admin/configuracion", data={"app_name": appsettings.get("app_name"),
                          "app_env": "qa", "smtp_provider": appsettings.get("smtp_provider")})
        assert appsettings.get("app_env") == "qa" and not appsettings.is_dev()
    finally:
        from app.database import new_session
        from app.models import Setting
        with new_session() as s:
            for k, v in (("ai_monthly_token_limit", prev_tope), ("app_env", prev_env)):
                st = s.get(Setting, k); st.value = v; s.add(st)
            s.commit()
            appsettings.load(s)


def test_numeros_formato_colombiano(super_client):
    """Montos y tokens se muestran con miles con punto y se guardan aunque lleguen con formato."""
    from app import appsettings
    from app.routers.admin import _numero
    from app.templating import cop, decimal, miles, usd
    assert miles(200000) == "200.000" and cop(4000) == "$4.000" and decimal(0.3) == "0,3"
    assert usd(0.06) == "US$0,0600" and usd(12.5) == "US$12,50"
    assert _numero("200.000") == "200000" and _numero("$4.000") == "4000"
    assert _numero("0,3", decimal=True) == "0.3" and _numero("0.3", decimal=True) == "0.3"
    assert _numero("1.234,5") == "1234"
    claves = ("ai_price_per_1m_usd", "ai_usd_to_cop", "ai_monthly_token_limit", "ai_monthly_cost_alert_cop")
    prev = {k: appsettings.get(k) for k in claves}
    try:
        super_client.post("/admin/configuracion/ia", data={
            "base_url": appsettings.get("ai_base_url"), "model": "m", "embedding_model": "e",
            "price_per_1m_usd": "0,3", "usd_to_cop": "4.100", "ai_monthly_token_limit": "250.000",
            "monthly_cost_alert_cop": "$150"})
        assert appsettings.get_float("ai_price_per_1m_usd") == 0.3 and appsettings.get_float("ai_usd_to_cop") == 4100
        assert appsettings.get_int("ai_monthly_token_limit") == 250000
        assert appsettings.get_float("ai_monthly_cost_alert_cop") == 150
        page = super_client.get("/admin/configuracion").text
        assert 'value="250.000"' in page and 'value="4.100"' in page and 'value="0,3"' in page
        r = super_client.post("/admin/configuracion/ia", follow_redirects=False, data={
            "base_url": appsettings.get("ai_base_url"), "model": "m", "embedding_model": "e",
            "ai_monthly_token_limit": "mucho"})
        assert "err=" in r.headers["location"]
    finally:
        from app.database import new_session
        from app.models import Setting
        with new_session() as s:
            for k, v in prev.items():
                st = s.get(Setting, k); st.value = v; s.add(st)
            s.commit()
            appsettings.load(s)


def test_adjunto_asistente_se_valida_sin_ia(admin_client, monkeypatch):
    """Formato, tamaño o contenido inválidos se rechazan antes de llamar a la IA."""
    from app.services import ai, documents
    llamadas = []
    monkeypatch.setattr(ai, "answer_stream", lambda *a, **k: llamadas.append(1) or iter(["ok"]))
    page = admin_client.get("/asistente").text
    assert 'id="attach-btn"' in page and 'data-ext=".pdf,.docx,.doc,.txt,.md"' in page
    casos = [("datos.xlsx", b"PK\x03\x04", "no permitido"),
             ("falso.pdf", b"esto no es un pdf", "no es un"),
             ("vacio.txt", b"", "vacío"),
             ("grande.txt", b"a" * (documents.max_bytes("asistente_adjunto_max_mb") + 1), "supera el máximo")]
    for nombre, contenido, esperado in casos:
        r = admin_client.post("/asistente/stream", data={"message": "", "mode": "ask"},
                              files={"file": (nombre, contenido)})
        assert esperado in r.text, (nombre, r.text)
    assert not llamadas                                                          # nunca llegó a la IA
    assert documents.firma_valida("ok.pdf", b"%PDF-1.7") and documents.firma_valida("ok.md", "á".encode())


def test_alerta_gasto_menor_que_costo_del_tope(super_client):
    """Precio US$1/1M, tasa $4.000, tope 4.000.000 tokens = $16.000: la alerta debe ser menor."""
    from app import appsettings
    from app.routers.admin import _alerta_incoherente
    assert _alerta_incoherente("1", "4000", "4000000", "12000") == ""
    assert "menor que lo que cuesta el tope ($16.000)" in _alerta_incoherente("1", "4000", "4000000", "16000")
    assert "precio 0" in _alerta_incoherente("0", "4000", "4000000", "500")
    assert _alerta_incoherente("1", "4000", "0", "999999") == ""                # sin tope: libre
    claves = ("ai_price_per_1m_usd", "ai_usd_to_cop", "ai_monthly_token_limit", "ai_monthly_cost_alert_cop")
    prev = {k: appsettings.get(k) for k in claves}
    base = {"base_url": appsettings.get("ai_base_url"), "model": "m", "embedding_model": "e",
            "price_per_1m_usd": "1", "usd_to_cop": "4.000", "ai_monthly_token_limit": "4.000.000"}
    try:
        r = super_client.post("/admin/configuracion/ia", follow_redirects=False,
                              data={**base, "monthly_cost_alert_cop": "20.000"})
        assert "err=" in r.headers["location"] and appsettings.get_float("ai_monthly_cost_alert_cop") != 20000
        super_client.post("/admin/configuracion/ia", data={**base, "monthly_cost_alert_cop": "12.000"})
        assert appsettings.get_float("ai_monthly_cost_alert_cop") == 12000
        assert 'id="ai-alerta-calc"' in super_client.get("/admin/configuracion").text
    finally:
        from app.database import new_session
        from app.models import Setting
        with new_session() as s:
            for k, v in prev.items():
                st = s.get(Setting, k); st.value = v; s.add(st)
            s.commit()
            appsettings.load(s)


def test_estados_consumo_por_usuario():
    """Normal / pasó la alerta / sin IA (tope alcanzado), con el escenario 1 USD, $4.000, tope 4M, alerta $12.000."""
    from app import appsettings
    from app.auth import hash_password
    from app.database import new_session
    from app.models import AIUsage, Setting, User, now
    from app.services import ai_metrics
    vals = {"ai_price_per_1m_usd": "1", "ai_usd_to_cop": "4000", "ai_monthly_token_limit": "4000000",
            "ai_monthly_cost_alert_cop": "12000"}
    with new_session() as s:
        prev = {k: s.get(Setting, k).value for k in vals}
        for k, v in vals.items():
            st = s.get(Setting, k); st.value = v; s.add(st)
        s.commit(); appsettings.load(s)
        ids = {}
        for nombre, tk in (("normal", 2_000_000), ("alerta", 3_200_000), ("sinia", 4_000_000)):
            u = User(email=f"estado.{nombre}@test.local", full_name=f"Estado {nombre}", rol_id=3,
                     password_hash=hash_password("ClaveTest#2026"))
            s.add(u); s.commit()
            s.add(AIUsage(user_id=u.id, feature="chat", model="m", total_tokens=tk, created_at=now()))
            ids[nombre] = f"Estado {nombre}"
        s.commit()
        try:
            r = ai_metrics.resumen(s, top=50)
            estado = {x["nombre"]: x["estado"] for x in r["top_usuarios"]}
            assert estado["Estado normal"] == "normal" and estado["Estado alerta"] == "alerta"
            assert estado["Estado sinia"] == "sin_ia"
            assert r["kpi"]["sin_ia"] >= 1 and r["kpi"]["sobre_alerta"] >= 1
        finally:
            for k, v in prev.items():
                st = s.get(Setting, k); st.value = v; s.add(st)
            s.commit(); appsettings.load(s)


def test_respuesta_cortada_por_longitud_avisa(monkeypatch):
    """Si el modelo agota el cupo (p. ej. por razonamiento interno), se avisa en vez de cortar en silencio."""
    from types import SimpleNamespace as NS
    from app.database import new_session
    from app.services import ai

    def parte(texto=None, fin=None, usage=None):
        return NS(choices=[NS(delta=NS(content=texto), finish_reason=fin)] if texto is not None or fin else [], usage=usage)

    class Cliente:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    assert kw["max_tokens"] == ai.MAX_TOKENS_RESPUESTA
                    return iter([parte("Lineamiento [Repo]("), parte("", "length"),
                                 parte(usage=NS(prompt_tokens=10, completion_tokens=5, total_tokens=15))])
    monkeypatch.setattr(ai, "_get_client", lambda s: (Cliente, {"model": "m"}))
    monkeypatch.setattr(ai, "_build_messages", lambda *a, **k: ([{"role": "user", "content": "x"}], [], []))
    with new_session() as s:
        partes = list(ai.answer_stream(s, None, "hola"))
    texto = "".join(p for p in partes if isinstance(p, str))
    assert "se cortó por longitud" in texto


def test_carga_eventos_ia_respeta_tope(super_client, monkeypatch):
    """Calendario → cargar con IA: con el tope alcanzado no llama al proveedor; la vista previa pinta bien."""
    from app.services import ai
    llamadas = []
    monkeypatch.setattr(ai, "over_monthly_limit", lambda s, uid: True)
    monkeypatch.setattr(ai, "parse_calendar_events", lambda *a: llamadas.append(1) or ([], ""))
    r = super_client.post("/admin/calendario/ia", data={"prompt": "reunión mañana 9am"}, follow_redirects=False)
    assert "tope" in r.headers["location"] and not llamadas
    monkeypatch.setattr(ai, "over_monthly_limit", lambda s, uid: False)
    monkeypatch.setattr(ai, "parse_calendar_events", lambda *a: ([{"event_date": "2026-12-01", "event_time": "09:00",
                        "category": "recordatorio", "title": "Reunión", "description": ""}], ""))
    r = super_client.post("/admin/calendario/ia", data={"prompt": "reunión"})
    assert r.status_code == 200 and "Reunión" in r.text and "Correo diario automático" in r.text


def test_kb_estado_reindexar_por_modelo(super_client, monkeypatch):
    """Base de conocimiento dice si cada documento está al día con el modelo de embeddings
    configurado, o si hay que reindexar (cambió el proveedor/modelo o no tiene huella)."""
    from app import appsettings
    from app.database import new_session
    from app.models import KBChunk, KBDocument
    from app.services import ai

    def falso_embed(session, texts, allow_local=True, modelo=None):
        if modelo is not None:
            modelo.append("modelo-a")
        return [[0.1, 0.2, 0.3] for _ in texts]
    monkeypatch.setattr(ai, "_embed", falso_embed)
    monkeypatch.setattr(ai, "modelo_embeddings_actual", lambda: "modelo-a")
    with new_session() as s:
        d = KBDocument(title="Doc estado modelo", source_filename="d.txt")
        s.add(d); s.commit(); s.refresh(d)
        ai.index_document(s, d, "Texto de prueba para indexar. " * 20)
        assert {c.embedding_model for c in s.exec(__import__("sqlmodel").select(KBChunk)
                .where(KBChunk.document_id == d.id)).all()} == {"modelo-a"}
    page = super_client.get("/admin/kb").text
    assert "Al día" in page
    monkeypatch.setattr(ai, "modelo_embeddings_actual", lambda: "modelo-b")      # cambió el proveedor
    page = super_client.get("/admin/kb").text
    assert "Reindexar · Otro modelo" in page and "necesitan reindexar" in page


def test_cliente_ia_con_limite_de_espera(monkeypatch):
    """El cliente de IA no espera 10 min ni reintenta 2 veces (valores por defecto del SDK)."""
    from app import appsettings
    from app.services import ai
    monkeypatch.setattr(appsettings, "get", lambda k: {"ai_api_key": "sk-prueba", "ai_base_url": "",
                        "ai_model": "m", "ai_embedding_model": "e"}.get(k, ""))
    ai.reset_client()
    client, _ = ai._get_client(None)
    assert client.max_retries == ai.IA_REINTENTOS == 1
    assert getattr(client.timeout, "read", client.timeout) == ai.IA_TIMEOUT_S == 90.0
    ai.reset_client()


def test_mejorar_riesgo_queda_marcado_en_historial(admin_client, monkeypatch):
    from sqlmodel import select
    from app.database import new_session
    from app.models import ChatMessage
    from app.services import ai
    monkeypatch.setattr(ai, "improve_risk", lambda s, uid, t: ("### Riesgo corregido\\nDebido a…", []))
    admin_client.post("/asistente/stream", data={"message": "no llegan los documentos", "mode": "risk"})
    with new_session() as s:
        m = s.exec(select(ChatMessage).where(ChatMessage.role == "user").order_by(ChatMessage.id.desc())).first()
    assert m.content == "Mejorar riesgo: no llegan los documentos"


def test_reglas_mejorar_riesgo_y_largo(admin_client, monkeypatch):
    """Mejorar riesgo: 3+ palabras, no pregunta, máx. 1.500, sin adjunto; toda pregunta máx. 4.000. Sin llamar a la IA."""
    from app.services import ai
    llamadas = []
    monkeypatch.setattr(ai, "improve_risk", lambda *a: llamadas.append(1) or ("ok", []))
    monkeypatch.setattr(ai, "answer_stream", lambda *a, **k: llamadas.append(1) or iter([{"sources": [], "text": ""}]))
    casos = [({"message": "hola", "mode": "risk"}, "al menos 3 palabras"),
             ({"message": "a y o", "mode": "risk"}, "al menos 3 palabras"),
             ({"message": "¿cómo redacto un riesgo?", "mode": "risk"}, "parece una pregunta"),
             ({"message": "retraso entrega documentos " * 60, "mode": "risk"}, "máximo es 1.500"),
             ({"message": "x " * 2100, "mode": "ask"}, "máximo es 4.000")]
    for data, esperado in casos:
        r = admin_client.post("/asistente/stream", data=data)
        assert esperado in r.text, (data["message"][:30], r.text)
    r = admin_client.post("/asistente/stream", data={"message": "retraso en documentos", "mode": "risk"},
                          files={"file": ("a.txt", b"hola mundo")})
    assert "quita el adjunto" in r.text
    assert not llamadas                                                          # nada llegó a la IA
    admin_client.post("/asistente/stream", data={"message": "retraso en la entrega de documentos", "mode": "risk"})
    assert llamadas                                                              # el válido sí se procesa


def test_configuracion_cada_card_guarda_lo_suyo(super_client):
    """Aplicación y Correo tienen su propio Guardar: guardar una no toca la otra."""
    from app import appsettings
    page = super_client.get("/admin/configuracion").text
    assert "Guardar aplicación" in page and "Guardar correo" in page and "Guardar configuración" not in page
    antes = {k: appsettings.get(k) for k in ("smtp_provider", "smtp_user", "smtp_from", "app_name")}
    super_client.post("/admin/configuracion", data={"app_name": antes["app_name"], "app_env": appsettings.get("app_env"),
                      "base_url": appsettings.get("base_url")})
    assert all(appsettings.get(k) == v for k, v in antes.items())              # el correo no cambió


def test_mailing_repetido_no_se_reenvia(admin_client, monkeypatch):
    """Pulsar Enviar varias veces: el mismo mailing no sale de nuevo antes de 60 s."""
    from app.routers import admin as admin_mod
    enviados = []
    monkeypatch.setattr(admin_mod, "send_email", lambda *a, **k: enviados.append(a[2]))
    admin_mod._MAILINGS_RECIENTES.clear()
    datos = {"recipient_ids": ["1"], "start": "2026-11-25", "end": "2026-11-25", "fmt": "html_visual"}
    r1 = admin_client.post("/admin/calendario/mailing", data=datos, follow_redirects=False)
    r2 = admin_client.post("/admin/calendario/mailing", data=datos, follow_redirects=False)
    assert "ok=" in r1.headers["location"] and "ya se envi" in r2.headers["location"].replace("%20", " ")
    assert len(enviados) == 1
    otro = {**datos, "fmt": "pdf"}                                               # otro envío distinto sí sale
    admin_client.post("/admin/calendario/mailing", data=otro, follow_redirects=False)
    assert len(enviados) == 2


def test_antidoble_rechaza_misma_accion_en_proceso():
    """Middleware: la misma acción (usuario + ruta) mientras la anterior sigue en proceso se rechaza."""
    import asyncio
    from app.antidoble import AntiDobleEnvioMiddleware, _en_proceso
    respuestas = []

    async def app(scope, receive, send):
        await asyncio.sleep(0.05)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def enviar(msg):
        if msg["type"] == "http.response.start":
            respuestas.append(msg["status"])

    mw = AntiDobleEnvioMiddleware(app)
    scope = {"type": "http", "method": "POST", "path": "/admin/calendario/mailing",
             "session": {"user_id": 7}, "headers": [(b"referer", b"http://x/admin/calendario")]}

    async def main():
        await asyncio.gather(mw(scope, None, enviar), mw(scope, None, enviar))
        await mw({**scope, "session": {"user_id": 8}}, None, enviar)            # otro usuario: libre
    asyncio.run(main())
    assert sorted(respuestas) == [200, 200, 303] and not _en_proceso


def test_error_de_correo_en_lenguaje_claro():
    """La campana y 'Últimos envíos' dicen la causa y qué hacer; el error técnico va a Logs."""
    import smtplib
    from app.services.mailer import causa_error
    assert "usuario o la contraseña" in causa_error([smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")])
    assert "cerró la conexión" in causa_error([smtplib.SMTPServerDisconnected("Connection unexpectedly closed")] * 2)
    assert "remitente" in causa_error([smtplib.SMTPSenderRefused(553, b"no", "x@y.com")])
    assert "No se pudo conectar" in causa_error([TimeoutError("timed out")])


def test_adjuntos_configurables_mailing(admin_client, super_client, monkeypatch):
    """Cantidad, tipos y pesos de los anexos salen de settings (Configuración → Archivos adjuntos)."""
    from app import appsettings
    from app.routers import admin as admin_mod
    enviados = []
    monkeypatch.setattr(admin_mod, "send_email", lambda *a, **k: enviados.append(k.get("attachments")))
    claves = ("mailing_adjuntos_max_archivos", "mailing_adjuntos_tipos", "mailing_adjuntos_max_mb", "mailing_adjuntos_total_mb")
    prev = {k: appsettings.get(k) for k in claves}
    base = {"recipient_ids": ["1"], "start": "2026-11-25", "end": "2026-11-25", "fmt": "html_visual"}
    try:
        r = super_client.post("/admin/configuracion/adjuntos", follow_redirects=False, data={
            "asistente_adjunto_tipos": ".pdf,.txt", "asistente_adjunto_max_mb": "10",
            "mailing_adjuntos_tipos": "pdf, .TXT", "mailing_adjuntos_max_archivos": "2",
            "mailing_adjuntos_max_mb": "1", "mailing_adjuntos_total_mb": "2",
            "kb_archivo_tipos": ".pdf,.docx,.doc,.txt,.md", "kb_archivo_max_mb": "20"})
        assert "ok=" in r.headers["location"] and appsettings.get("mailing_adjuntos_tipos") == ".pdf,.txt"
        admin_mod._MAILINGS_RECIENTES.clear()
        tres = [("files", (f"a{i}.txt", b"hola")) for i in range(3)]
        r = admin_client.post("/admin/calendario/mailing", data=base, files=tres, follow_redirects=False)
        assert "M%C3%A1ximo%202" in r.headers["location"] or "Máximo 2" in r.headers["location"]
        r = admin_client.post("/admin/calendario/mailing", data=base, files=[("files", ("x.exe", b"MZ"))], follow_redirects=False)
        assert "tipo" in r.headers["location"].replace("%20", " ")
        r = admin_client.post("/admin/calendario/mailing", data=base, files=[("files", ("g.pdf", b"a" * (1024 * 1024 + 1)))],
                              follow_redirects=False)
        assert "supera" in r.headers["location"].replace("%20", " ")
        assert not enviados
        admin_client.post("/admin/calendario/mailing", data=base, files=[("files", ("ok.txt", b"hola"))])
        assert len(enviados) == 1
        # Validaciones de la card: el asistente no admite tipos que la app no sabe leer.
        r = super_client.post("/admin/configuracion/adjuntos", follow_redirects=False, data={
            "asistente_adjunto_tipos": ".xlsx", "asistente_adjunto_max_mb": "10", "mailing_adjuntos_tipos": ".pdf",
            "mailing_adjuntos_max_archivos": "5", "mailing_adjuntos_max_mb": "10", "mailing_adjuntos_total_mb": "15",
            "kb_archivo_tipos": ".pdf", "kb_archivo_max_mb": "20"})
        assert "err=" in r.headers["location"] and appsettings.get("asistente_adjunto_tipos") == ".pdf,.txt"
        assert "Archivos adjuntos" in super_client.get("/admin/configuracion").text
    finally:
        from app.database import new_session
        from app.models import Setting
        with new_session() as s:
            for k, v in {**prev, "asistente_adjunto_tipos": ".pdf,.docx,.doc,.txt,.md"}.items():
                st = s.get(Setting, k); st.value = v; s.add(st)
            s.commit(); appsettings.load(s)


def test_limites_de_uso_configurables(admin_client, super_client):
    """Largo de mensajes y riesgos salen de settings (Configuración → Límites de uso)."""
    from app import appsettings
    claves = ("asistente_max_caracteres", "riesgo_min_palabras", "riesgo_max_caracteres",
              "usuarios_import_max_kb", "usuarios_import_max_filas", "mailing_repetir_segundos")
    prev = {k: appsettings.get(k) for k in claves}
    try:
        r = super_client.post("/admin/configuracion/limites", follow_redirects=False, data={
            "asistente_max_caracteres": "1.000", "riesgo_min_palabras": "5", "riesgo_max_caracteres": "500",
            "usuarios_import_max_kb": "1024", "usuarios_import_max_filas": "2.000", "mailing_repetir_segundos": "60"})
        assert "ok=" in r.headers["location"] and appsettings.get_int("asistente_max_caracteres") == 1000
        r = admin_client.post("/asistente/stream", data={"message": "retraso entrega documentos matrícula", "mode": "risk"})
        assert "al menos 5 palabras" in r.text                                   # usa el valor configurado
        r = admin_client.post("/asistente/stream", data={"message": "x " * 600, "mode": "ask"})
        assert "máximo es 1.000" in r.text
        page = admin_client.get("/asistente").text
        assert 'maxlength="1000"' in page and 'data-riesgo-min="5"' in page
        r = super_client.post("/admin/configuracion/limites", follow_redirects=False, data={
            "asistente_max_caracteres": "1000", "riesgo_min_palabras": "3", "riesgo_max_caracteres": "5000",
            "usuarios_import_max_kb": "1024", "usuarios_import_max_filas": "2000", "mailing_repetir_segundos": "60"})
        assert "err=" in r.headers["location"]                                   # riesgo > mensaje: no
    finally:
        from app.database import new_session
        from app.models import Setting
        with new_session() as s:
            for k, v in prev.items():
                st = s.get(Setting, k); st.value = v; s.add(st)
            s.commit(); appsettings.load(s)


def test_correo_completo_en_base(super_client, monkeypatch):
    """Servidor, puerto, seguridad, nombre del remitente y responder a quedan en la base y se usan al enviar."""
    from app import appsettings
    from app.services import mailer
    claves = ("smtp_provider", "smtp_host", "smtp_port", "smtp_security", "smtp_user", "smtp_password",
              "smtp_from", "smtp_from_name", "smtp_reply_to")
    prev = {k: appsettings.get(k) for k in claves}
    try:
        r = super_client.post("/admin/configuracion/correo", follow_redirects=False, data={
            "smtp_provider": "custom", "smtp_host": "Mail.Empresa.com", "smtp_port": "2525", "smtp_security": "starttls",
            "smtp_user": "notifica@empresa.com", "smtp_password": "clave-prueba", "smtp_from": "",
            "smtp_from_name": "Intranet XM ISA", "smtp_reply_to": "soporte@empresa.com"})
        assert "ok=" in r.headers["location"]
        assert appsettings.get("smtp_host") == "mail.empresa.com" and appsettings.get("smtp_port") == "2525"
        assert mailer.candidatos()[0] == ("mail.empresa.com", 2525, "starttls")
        msg = mailer._build_message("notifica@empresa.com", ["a@b.com"], "Asunto", "<p>x</p>")
        assert "From: Intranet XM ISA <notifica@empresa.com>" in msg and "Reply-To: soporte@empresa.com" in msg
        # Sin servidor no se guarda; correo mal escrito tampoco; cambiar de cuenta exige la contraseña.
        for datos, motivo in (({"smtp_host": "", "smtp_user": "x@empresa.com", "smtp_password": "c"}, "servidor"),
                              ({"smtp_host": "mail.empresa.com", "smtp_user": "no-es-correo", "smtp_password": "c"}, "correo"),
                              ({"smtp_host": "mail.empresa.com", "smtp_user": "otra@empresa.com"}, "contrase")):
            r = super_client.post("/admin/configuracion/correo", follow_redirects=False,
                                  data={"smtp_provider": "custom", "smtp_port": "587", "smtp_security": "starttls", **datos})
            assert "err=" in r.headers["location"], motivo
        assert appsettings.get("smtp_user") == "notifica@empresa.com"
        # Cambiar de proveedor: la cuenta, la contraseña y el remitente deben ser del nuevo.
        super_client.post("/admin/configuracion/correo", data={
            "smtp_provider": "custom", "smtp_host": "mail.empresa.com", "smtp_port": "2525", "smtp_security": "starttls",
            "smtp_user": "notifica@empresa.com", "smtp_from": "notifica@empresa.com", "smtp_from_name": "Intranet XM ISA"})
        gmail = {"smtp_provider": "gmail", "smtp_host": "smtp.gmail.com", "smtp_port": "587", "smtp_security": "starttls"}
        for datos, motivo in (({"smtp_user": "notifica@empresa.com", "smtp_password": "c"}, "cuenta"),
                              ({"smtp_user": "nueva@gmail.com", "smtp_from": "notifica@empresa.com", "smtp_password": "c"}, "remitente"),
                              ({"smtp_user": "nueva@gmail.com"}, "contrase")):
            r = super_client.post("/admin/configuracion/correo", follow_redirects=False, data={**gmail, **datos})
            assert "err=" in r.headers["location"] and "proveedor" in __import__("urllib.parse").parse.unquote(r.headers["location"]), motivo
        assert appsettings.get("smtp_provider") == "custom"
        r = super_client.post("/admin/configuracion/correo", follow_redirects=False, data={
            **gmail, "smtp_user": "nueva@gmail.com", "smtp_password": "clave-app", "smtp_from": "",
            "smtp_from_name": "Intranet XM ISA"})
        assert "ok=" in r.headers["location"] and appsettings.get("smtp_user") == "nueva@gmail.com"
        assert appsettings.get("smtp_from") == "" and appsettings.get("smtp_from_name") == "Intranet XM ISA"
        # Probar conexión: mensaje claro, sin enviar correos.
        monkeypatch.setattr(mailer, "probar_conexion", lambda: (False, "El servidor de correo rechazó el usuario o la contraseña."))
        r = super_client.post("/admin/configuracion/correo/probar", follow_redirects=False)
        assert "err=" in r.headers["location"] and "rechaz" in __import__("urllib.parse").parse.unquote(r.headers["location"])
    finally:
        from app.database import new_session
        from app.models import Setting
        with new_session() as s:
            for k, v in prev.items():
                st = s.get(Setting, k); st.value = v; s.add(st)
            s.commit(); appsettings.load(s)


def test_permisos_por_card_de_configuracion(admin_client, super_client):
    """Archivos adjuntos y Límites de uso tienen su propio permiso (matriz). El Administrador base no los tiene."""
    from app import permisos
    assert {"admin_adjuntos:editar", "admin_limites:editar"} <= permisos.PERMISOS_VALIDOS
    rutas = dict(permisos.rutas_post())
    assert rutas["^/admin/configuracion/adjuntos$"] == "admin_adjuntos:editar"
    assert rutas["^/admin/configuracion/limites$"] == "admin_limites:editar"
    page = admin_client.get("/admin/configuracion").text
    assert 'id="adjuntos"' not in page and 'id="limites"' not in page             # sin ver: no aparecen
    assert admin_client.post("/admin/configuracion/limites", data={}, follow_redirects=False).status_code == 403
    page = super_client.get("/admin/configuracion").text
    assert 'id="adjuntos"' in page and 'id="limites"' in page
    matriz = super_client.get("/admin/roles?rol=2").text
    assert "Configuración · Archivos adjuntos" in matriz and "Configuración · Límites de uso" in matriz


def test_hora_correo_diario_configurable(admin_client, monkeypatch):
    """La hora del correo automático sale de settings y la tarea se reprograma sin reiniciar."""
    from apscheduler.schedulers.background import BackgroundScheduler
    from app import appsettings
    from app.services import scheduler
    prev = appsettings.get("mailing_daily_hora")
    sch = BackgroundScheduler(timezone="America/Bogota")
    sch.add_job(scheduler._daily_calendar_job, "cron", day_of_week="mon-fri", hour=7, minute=30, id="daily_calendar")
    monkeypatch.setattr(scheduler, "_scheduler", sch)
    try:
        r = admin_client.post("/admin/configuracion/correo-diario",
                              data={"mailing_subject": appsettings.get("mailing_subject"), "mailing_daily_hora": "18:45",
                                    "recipient_ids": ["1"]}, follow_redirects=False)
        assert "ok=" in r.headers["location"] and appsettings.get("mailing_daily_hora") == "18:45"
        campos = {f.name: str(f) for f in sch.get_job("daily_calendar").trigger.fields}
        assert campos["hour"] == "18" and campos["minute"] == "45" and campos["day_of_week"] == "mon-fri"
        assert "L–V · 18:45" in admin_client.get("/admin/calendario").text and "L–V · 18:45" in admin_client.get("/admin/configuracion").text
        r = admin_client.post("/admin/configuracion/correo-diario",
                              data={"mailing_subject": "x", "mailing_daily_hora": "25:99"}, follow_redirects=False)
        assert "err=" in r.headers["location"] and appsettings.get("mailing_daily_hora") == "18:45"
    finally:
        from app.database import new_session
        from app.models import Setting
        with new_session() as s:
            st = s.get(Setting, "mailing_daily_hora"); st.value = prev; s.add(st); s.commit(); appsettings.load(s)


def test_correo_diario_en_configuracion_con_permiso(admin_client, super_client):
    """El correo diario se configura en Configuración con su propio permiso; el Administrador base lo tiene."""
    from app import permisos
    assert {"admin_correo_diario:ver", "admin_correo_diario:editar"} <= permisos.de_rol(2)
    rutas = dict(permisos.rutas_post())
    assert rutas["^/admin/configuracion/correo-diario$"] == "admin_correo_diario:editar"
    assert rutas["^/admin/configuracion/correo-diario/interruptor$"] == "admin_correo_diario:editar"
    page = admin_client.get("/admin/configuracion").text
    assert 'id="correo-diario"' in page and "Guardar correo diario" in page and 'id="mailing-toggle-sw"' in page
    assert "Configuración · Correo diario" in super_client.get("/admin/roles?rol=2").text


def test_restaurar_eliminados_no_se_menciona_a_otros_roles(admin_client, super_client):
    """Restaurar lo eliminado es una herramienta interna del Superadministrador: ningún
    otro rol ve la pestaña, el botón ni menciones en ayudas o en la matriz de roles."""
    import re
    for ruta in ("/admin/usuarios", "/admin/kb", "/admin/calendario", "/admin/roles", "/admin/roles?nuevo=1",
                 "/admin/configuracion"):
        visible = re.sub(r"<script[\s\S]*?</script>|<[^>]+>", " ", admin_client.get(ruta).text)
        assert "Restaur" not in visible and "Eliminados" not in visible and "eliminados" not in visible.replace(
            "No hay usuarios eliminados", ""), ruta
    assert "Restaurar seleccionados" in super_client.get("/admin/usuarios?eliminados=1").text


def test_rol_sin_permisos_no_se_guarda(super_client):
    """Crear o guardar un rol exige al menos un permiso marcado."""
    from app import permisos
    r = super_client.post("/admin/roles/crear", data={"nombre": "Rol vacío"}, follow_redirects=False)
    assert "err=" in r.headers["location"] and _rol_id("rol_vacio") is None
    super_client.post("/admin/roles/crear", data={"nombre": "Rol con uno", "perm": ["calendario:ver"]})
    rid = permisos.roles()[_rol_id("rol_con_uno")]["id"]
    r = super_client.post(f"/admin/roles/{rid}/permisos", data={"nombre": "Rol con uno"}, follow_redirects=False)
    assert "err" in r.headers["location"] and permisos.de_rol(_rol_id("rol_con_uno")) == {"calendario:ver"}
    assert 'id="rol-guardar"' in super_client.get("/admin/roles?nuevo=1").text
    super_client.post(f"/admin/roles/{rid}/borrar")


def test_rango_de_roles_no_se_muestra(super_client, admin_client):
    """El rango (id del rol) es una regla interna: la pantalla de roles no lo muestra."""
    import re
    for cli in (super_client, admin_client):
        for ruta in ("/admin/roles", "/admin/roles?nuevo=1"):
            visible = re.sub(r"<script[\s\S]*?</script>|<[^>]+>", " ", cli.get(ruta).text).lower()
            assert "rango" not in visible and "nivel" not in visible, ruta


def test_boton_limpiar_conversacion(admin_client, monkeypatch):
    """Limpiar: desactivado sin conversación, activo con mensajes y con confirmación."""
    admin_client.post("/asistente/limpiar")
    page = admin_client.get("/asistente").text
    assert 'id="chat-limpiar"' in page and "No hay conversación para limpiar" in page
    from app.services import ai
    monkeypatch.setattr(ai, "answer_stream", lambda *a, **k: iter(["hola", {"sources": [], "text": "hola"}]))
    admin_client.post("/asistente/stream", data={"message": "hola asistente", "mode": "ask"})
    page = admin_client.get("/asistente").text
    assert "Borra la conversación de esta pantalla" in page and "¿Limpiar la conversación?" in page


def test_renombrar_rol_no_rompe_usuarios(super_client):
    """El usuario guarda el id del rol (llave foránea): renombrar el rol no cambia
    a qué rol pertenece ni sus permisos."""
    from app import permisos
    from app.auth import hash_password
    from app.database import new_session
    from app.models import User
    super_client.post("/admin/roles/crear", data={"nombre": "Revisor", "perm": ["calendario:ver"]})
    rid = _rol_id("revisor")
    with new_session() as s:
        u = User(email="revisor@test.local", full_name="Revisor", rol_id=rid, password_hash=hash_password("ClaveTest#2026"))
        s.add(u); s.commit(); uid = u.id
    super_client.post(f"/admin/roles/{rid}/permisos", data={"nombre": "Revisor de calidad", "perm": ["calendario:ver"]})
    assert permisos.roles()[rid]["nombre"] == "Revisor de calidad"
    with new_session() as s:
        u = s.get(User, uid)
        assert u.rol_id == rid and permisos.tiene(u, "calendario", "ver") and permisos.nombre(u.rol_id) == "Revisor de calidad"
        s.delete(u); s.commit()
    super_client.post(f"/admin/roles/{rid}/borrar")


def test_matriz_solo_muestra_lo_que_quien_edita_tiene(admin_client, super_client):
    """Un rol de menor rango solo ve en la matriz los permisos que él tiene: todo lo visible
    lo puede asignar; no ve lo demás ni avisos de 'no puedes'."""
    from app import permisos
    page = admin_client.get("/admin/roles?nuevo=1").text
    assert 'value="admin_logs:ver"' not in page and "Configuración · Aplicación" not in page   # el admin no los tiene
    assert 'value="admin_usuarios:crear"' in page and "No puedes dar un permiso" not in page
    assert 'value="admin_roles:eliminar"' not in page                                         # tampoco esa acción
    assert all(f'value="{p}"' in super_client.get("/admin/roles?nuevo=1").text for p in permisos.PERMISOS_VALIDOS)


def test_cabeceras_de_seguridad_en_toda_respuesta(client):
    """Hallazgo de seguridad: HSTS (y endurecimiento básico) en 200, 3xx, 404 y estáticos."""
    for ruta in ("/health", "/login", "/", "/no-existe", "/static/js/app.js"):
        r = client.get(ruta, follow_redirects=False)
        assert r.headers.get("strict-transport-security") == "max-age=31536000", ruta
        assert r.headers.get("x-content-type-options") == "nosniff", ruta
        assert r.headers.get("x-frame-options") == "DENY", ruta


def test_docs_api_solo_en_local(client, monkeypatch):
    """/docs, /redoc y /openapi.json no se exponen fuera de Local (listan todas las rutas sin login)."""
    from app import appsettings
    for ruta in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(ruta).status_code == 200, ruta
    monkeypatch.setattr(appsettings, "is_dev", lambda: False)
    for ruta in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(ruta).status_code == 404, ruta


def test_bloqueo_por_intentos_fallidos(client, super_client):
    """5 fallos seguidos bloquean la cuenta (aun con la clave correcta); Desbloquear la libera
    y un ingreso correcto reinicia el contador. Parámetros en Configuración → Aplicación."""
    from app.auth import hash_password
    from app.database import new_session
    from app.models import Notification, User
    from sqlmodel import select
    correo, clave = "bloqueo.login@test.local", "Prueba#Local2026"
    with new_session() as s:
        s.add(User(email=correo, full_name="Bloqueo Login", password_hash=hash_password(clave), rol_id=3))
        s.commit()
        uid = s.exec(select(User.id).where(User.email == correo)).one()

    def entrar(pw):
        return client.post("/login", data={"email": correo, "password": pw}, follow_redirects=False)

    # Fallos que no llegan al tope: un ingreso correcto reinicia el contador.
    for _ in range(4):
        assert "incorrectos" in entrar("mala").text
    assert entrar(clave).status_code == 303
    client.get("/logout")
    for _ in range(4):
        assert "incorrectos" in entrar("mala").text
    r = entrar("mala")                                   # 5.º fallo seguido: bloquea
    assert "Demasiados intentos fallidos" in r.text and "en 5 minutos" in r.text
    r = entrar(clave)                                    # ni con la clave correcta
    assert r.status_code == 200 and "Demasiados intentos fallidos" in r.text
    with new_session() as s:
        assert s.exec(select(Notification).where(
            Notification.title.contains("Cuenta bloqueada por intentos fallidos"))).first()

    page = super_client.get("/admin/usuarios").text
    assert "Bloqueada hasta" in page and f"/admin/usuarios/{uid}/desbloquear" in page
    super_client.post(f"/admin/usuarios/{uid}/desbloquear")
    assert "Bloqueada hasta" not in super_client.get("/admin/usuarios").text
    assert entrar(clave).status_code == 303
    client.get("/logout")


def test_parametros_bloqueo_en_configuracion_aplicacion(super_client):
    from app import appsettings
    antes = {k: appsettings.get(k) for k in ("app_name", "base_url", "app_env")}
    page = super_client.get("/admin/configuracion").text
    assert 'name="login_intentos_max"' in page and 'name="login_bloqueo_minutos"' in page
    try:
        r = super_client.post("/admin/configuracion", data={**antes, "login_intentos_max": "2",
                                                              "login_bloqueo_minutos": "15"}, follow_redirects=False)
        assert "err=" in r.headers["location"] and appsettings.get("login_intentos_max") == "5"
        super_client.post("/admin/configuracion", data={**antes, "login_intentos_max": "7",
                                                        "login_bloqueo_minutos": "1.440"})
        assert appsettings.get("login_intentos_max") == "7"
        assert appsettings.get("login_bloqueo_minutos") == "1440"
    finally:
        super_client.post("/admin/configuracion", data={**antes, "login_intentos_max": "5",
                                                        "login_bloqueo_minutos": "5"})


def test_conversacion_se_reinicia_al_cambiar_la_base(admin_client, admin_email):
    """Acuerdo con el cliente (26/11/2026): si la base de conocimiento cambia después
    de iniciada la conversación, esta se reinicia y el usuario ve el aviso."""
    from datetime import timedelta
    from app.database import new_session
    from app.models import ChatMessage, KBDocument, User, now
    from sqlmodel import select
    with new_session() as s:
        uid = s.exec(select(User.id).where(User.email == admin_email)).one()
        for m in s.exec(select(ChatMessage).where(ChatMessage.user_id == uid)).all():
            s.delete(m)
        s.add(ChatMessage(user_id=uid, role="user", content="pregunta vieja", created_at=now() - timedelta(hours=2)))
        s.commit()
    admin_client.get("/asistente")          # otras pruebas pudieron cambiar la base antes
    with new_session() as s:
        s.add(ChatMessage(user_id=uid, role="user", content="pregunta vieja", created_at=now()))
        s.commit()
    assert "pregunta vieja" in admin_client.get("/asistente").text      # sin cambios: se conserva
    with new_session() as s:
        doc = KBDocument(title="Doc nuevo reinicio", source_filename="n.txt", version="1", updated_at=now() + timedelta(seconds=2))
        s.add(doc)
        s.commit()
        did = doc.id
    page = admin_client.get("/asistente").text
    assert "Se actualizó la base de conocimiento" in page and "pregunta vieja" not in page
    assert "la conversación se reinicia sola" in page
    assert "Se actualizó la base de conocimiento" not in admin_client.get("/asistente").text   # solo una vez
    with new_session() as s:
        s.delete(s.get(KBDocument, did))
        s.commit()


def test_contexto_documento_corto_completo_y_largo_por_partes():
    """El asistente tiene en cuenta los archivos de la base: un documento corto va
    completo (aunque la coincidencia esté en una sola parte) y uno largo, solo sus
    partes relevantes; además entran todos los documentos relacionados."""
    from app.database import new_session
    from app.models import KBChunk, KBDocument, now
    from app.services import ai
    corto = ("Instrucciones del prompt de historia de usuario: terminobuscadoxyz. " + "relleno " * 150
             + "FINAL-DEL-CORTO como debe cerrar la historia.")
    largo = ("terminobuscadoxyz aparece al inicio del largo. " + "contenido largo " * 900 + "COLA-DEL-LARGO")
    assert ai._completo([(p, None, 0, i) for i, p in enumerate(ai._chunk_text(corto))]) == corto
    ids = []
    with new_session() as s:
        for titulo, texto in (("Prompt corto", corto), ("Manual largo", largo)):
            d = KBDocument(title=titulo, source_filename=titulo + ".txt", version="1", updated_at=now())
            s.add(d)
            s.commit()
            ids.append(d.id)
            for i, parte in enumerate(ai._chunk_text(texto)):
                s.add(KBChunk(document_id=d.id, ordinal=i, content=parte, embedding=""))
            s.commit()
        contents, titles = ai.retrieve_with_sources(s, "terminobuscadoxyz", k=8)
        todo = "\n".join(contents)
        assert {"Prompt corto", "Manual largo"} <= set(titles)
        assert "FINAL-DEL-CORTO" in todo                 # el corto va completo
        assert "COLA-DEL-LARGO" not in todo              # del largo, solo lo relevante
        assert len(todo) <= ai._RAG_MAX_CHARS + 10
        for did in ids:
            for c in s.exec(__import__("sqlmodel").select(KBChunk).where(KBChunk.document_id == did)).all():
                s.delete(c)
            s.delete(s.get(KBDocument, did))
        s.commit()


def test_solo_proveedores_ia_probados(super_client):
    """Solo OpenAI y Gemini (probados de punta a punta); otra URL se rechaza."""
    from app import appsettings
    from app.services import ai
    assert ai.proveedor_valido("") and ai.proveedor_valido("https://api.openai.com/v1")
    assert ai.proveedor_valido("https://generativelanguage.googleapis.com/v1beta/openai/")
    assert not ai.proveedor_valido("https://api.deepseek.com")
    antes = appsettings.get("ai_base_url")
    r = super_client.post("/admin/configuracion/ia", data={"base_url": "https://api.groq.com/openai/v1",
                                                            "api_key": "gsk_prueba"}, follow_redirects=False)
    assert "no%20soportado" in r.headers["location"] and appsettings.get("ai_base_url") == antes
    page = super_client.get("/admin/configuracion").text
    assert 'value="gemini"' in page and 'value="deepseek"' not in page and 'value="custom">Personalizado</option>' not in page.split('id="ai-provider"')[1][:600]


def test_descargar_pdf_asistente_lleva_csrf(admin_client, app):
    """El botón Descargar PDF crea un formulario por código y usa form.submit(), que no
    dispara el evento submit: el JS debe sellarlo con el token CSRF antes de enviarlo
    (sin token el servidor responde 403 "La página expiró")."""
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app/static/js/app.js").read_text(encoding="utf-8")
    bloque = js[js.index('f.action = "/asistente/descargar"'):][:400]
    assert "sellarCSRF(f)" in bloque and bloque.index("sellarCSRF(f)") < bloque.index("f.submit()")
    r = admin_client.post("/asistente/descargar", data={"text": "Respuesta de prueba"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/pdf")
    from tests.conftest import _csrf_client  # noqa: F401  (el cliente de pruebas agrega el token)
    from starlette.testclient import TestClient
    sin_token = TestClient(app).post("/asistente/descargar", data={"text": "x"})
    assert sin_token.status_code in (303, 401, 403)


def test_importacion_rechaza_filas_y_ofrece_detalle(admin_client):
    """Cada fila se valida por separado: correo inválido, repetido o existente, sin
    nombre, rol o rol operativo inexistentes y contraseña débil se rechazan; las
    rechazadas se descargan en un Excel con su observación (sin contraseñas)."""
    import io
    import openpyxl
    from app.database import new_session
    from app.models import User
    from sqlmodel import select
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["email", "full_name", "role", "operative_role", "password"])
    filas = [
        ("bueno.uno@test.local", "Bueno Uno", "Colaborador", "Facilitador Metodológico", "ClaveTest#2026"),
        ("no-es-correo", "Malo Correo", "Colaborador", "gestor", "ClaveTest#2026"),
        ("bueno.uno@test.local", "Repetido", "Colaborador", "gestor", "ClaveTest#2026"),
        ("sin.nombre@test.local", "", "Colaborador", "gestor", "ClaveTest#2026"),
        ("rol.malo@test.local", "Rol Malo", "rolinventado", "gestor", "ClaveTest#2026"),
        ("orol.malo@test.local", "Orol Malo", "Colaborador", "xyz", "ClaveTest#2026"),
        ("clave.debil@test.local", "Clave Debil", "Colaborador", "gestor", "123"),
        ("bueno.dos@test.local", "Bueno Dos", 3, "ambos", "ClaveTest#2026"),
    ]
    for f in filas:
        ws.append(list(f))
    buf = io.BytesIO(); wb.save(buf)
    r = admin_client.post("/admin/usuarios/importar", follow_redirects=False,
                          files={"file": ("usuarios.xlsx", buf.getvalue(),
                                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    loc = r.headers["location"]
    assert "2%20usuario" in loc and "rechazos=" in loc
    with new_session() as s:
        creados = {u.email for u in s.exec(select(User).where(User.email.in_(
            [f[0] for f in filas]))).all()}
    assert creados == {"bueno.uno@test.local", "bueno.dos@test.local"}
    token = loc.split("rechazos=")[1]
    assert "Descargar filas rechazadas" in admin_client.get(loc).text
    d = admin_client.get(f"/admin/usuarios/importar/rechazados/{token}")
    assert d.status_code == 200 and "spreadsheetml" in d.headers["content-type"]
    rep = list(openpyxl.load_workbook(io.BytesIO(d.content)).active.iter_rows(values_only=True))
    assert rep[0] == ("fila", "email", "full_name", "role", "operative_role", "observacion")
    obs = {fila: o for fila, *_, o in rep[1:]}
    assert len(obs) == 6 and "inválido" in obs[3] and "repetido" in obs[4] and "nombre" in obs[5]
    assert "no existe" in obs[6] and "rol operativo" in obs[7] and "política" in obs[8]
    assert all("ClaveTest" not in str(c) for row in rep for c in row)          # sin contraseñas
    assert admin_client.get("/admin/usuarios/importar/rechazados/otro-token", follow_redirects=False).status_code == 303


def test_editar_correo_de_usuario(admin_client, admin_email):
    from app.auth import hash_password
    from app.database import new_session
    from app.models import User
    from sqlmodel import select
    with new_session() as s:
        s.add(User(email="correo.viejo@test.local", full_name="Correo Viejo", password_hash=hash_password("ClaveTest#2026"), rol_id=3))
        s.add(User(email="ocupado@test.local", full_name="Ocupado", password_hash=hash_password("ClaveTest#2026"), rol_id=3))
        s.commit()
        uid = s.exec(select(User.id).where(User.email == "correo.viejo@test.local")).one()
        yo = s.exec(select(User.id).where(User.email == admin_email)).one()
    assert f"/admin/usuarios/{uid}/correo" in admin_client.get("/admin/usuarios").text
    for malo in ("no-es-correo", "ocupado@test.local"):
        r = admin_client.post(f"/admin/usuarios/{uid}/correo", data={"email": malo}, follow_redirects=False)
        assert "err=" in r.headers["location"], malo
    r = admin_client.post(f"/admin/usuarios/{uid}/correo", data={"email": " Correo.Nuevo@Test.local "}, follow_redirects=False)
    assert "ok=" in r.headers["location"]
    with new_session() as s:
        assert s.get(User, uid).email == "correo.nuevo@test.local"
    assert "err=" in admin_client.post(f"/admin/usuarios/{yo}/correo", data={"email": "x@test.local"},
                                       follow_redirects=False).headers["location"]
