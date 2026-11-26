"""Envío de correo con AUTODETECCIÓN de proveedor y modo dual.

- El admin puede elegir un proveedor (Gmail, Outlook, Titan, Zoho, …) o dejar
  "Detección automática": el servidor/puerto/cifrado se deducen del proveedor o
  del dominio del correo (ver `smtp_providers.py`).
- Prueba varios candidatos (p. ej. 465/SSL y 587/STARTTLS) hasta que uno funcione.
- Si no hay usuario+contraseña ni servidor deducible, guarda el correo como
  mockup en data/mailings/ (no bloquea el desarrollo).
- Conexiones: la conexión a la base se SUELTA antes de hablar con el servidor de
  correo (release) y se toma otra, corta, solo para guardar el registro en mail_log.
"""
import smtplib
import ssl
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import List, Optional, Tuple

from sqlmodel import Session

from .. import appsettings, logs
from ..database import release
from ..models import MailLog, now
from .smtp_providers import _with_fallback, resolve_candidates

MAIL_DIR = Path("data/mailings")
_TIMEOUT = 20


def _remitente(sender: str) -> str:
    """Encabezado From con el nombre visible (smtp_from_name): "Intranet XM ISA <correo>"."""
    from email.utils import formataddr
    nombre = appsettings.get("smtp_from_name").strip()
    return formataddr((nombre, sender)) if nombre else sender


def _encabezados(m, sender: str, recipients: List[str], subject: str) -> None:
    m["Subject"] = subject
    m["From"] = _remitente(sender)
    m["To"] = ", ".join(recipients)
    responder = appsettings.get("smtp_reply_to").strip()
    if responder:
        m["Reply-To"] = responder


def _build_message(sender: str, recipients: List[str], subject: str, html: str,
                   attachments: Optional[List[Tuple[str, bytes, str]]] = None) -> str:
    """Arma el MIME (texto plano + HTML y adjuntos opcionales) y lo devuelve como string."""
    if attachments:
        outer = MIMEMultipart("mixed")
        _encabezados(outer, sender, recipients, subject)
        alt = MIMEMultipart("alternative")
        alt.attach(MIMEText(html, "html", "utf-8"))
        outer.attach(alt)
        for name, content, mime in attachments:
            part = MIMEApplication(content, _subtype=(mime or "application/octet-stream").split("/", 1)[-1])
            part.add_header("Content-Disposition", "attachment", filename=name)
            outer.attach(part)
        return outer.as_string()

    msg = MIMEMultipart("alternative")
    _encabezados(msg, sender, recipients, subject)
    msg.attach(MIMEText(html, "html", "utf-8"))
    return msg.as_string()


def _send_via(host: str, port: int, security: str, user: str, password: str,
              sender: str, recipients: List[str], msg_str: str) -> None:
    """Un intento de envío. Lanza excepción si falla."""
    if security == "ssl":
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL(host, port, timeout=_TIMEOUT, context=ctx) as server:
            if user:
                server.login(user, password)
            server.sendmail(sender, recipients, msg_str)
    else:
        with smtplib.SMTP(host, port, timeout=_TIMEOUT) as server:
            server.ehlo()
            if security == "starttls":
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
            if user:
                server.login(user, password)
            server.sendmail(sender, recipients, msg_str)


def _mockup(session: Session, subject: str, recipients: List[str], html: str,
            detail: str) -> MailLog:
    MAIL_DIR.mkdir(parents=True, exist_ok=True)
    stamp = now().strftime("%Y-%m-%d_%H-%M-%S")
    path = MAIL_DIR / f"{stamp}.html"
    path.write_text(html, encoding="utf-8")
    return _log(session, subject, recipients, "mockup", detail, html_path=str(path))


def causa_error(excs: list) -> str:
    """Causa de un envío fallido en lenguaje claro y qué hacer (el error técnico
    completo queda en Control → Logs, código MAIL-003)."""
    texto = " ".join(f"{type(e).__name__} {e}" for e in excs).lower()
    nombres = {type(e).__name__ for e in excs}
    if "SMTPAuthenticationError" in nombres or "535" in texto or "username and password not accepted" in texto:
        return ("El servidor de correo rechazó el usuario o la contraseña. Revisa en Configuración → Correo "
                "el usuario y la contraseña (en Gmail, la contraseña de aplicación).")
    if "SMTPSenderRefused" in nombres:
        return ("El servidor no permite enviar con ese remitente. En Configuración → Correo deja el Remitente "
                "vacío o pon la misma cuenta del usuario.")
    if "SMTPRecipientsRefused" in nombres:
        return "El servidor rechazó uno o más destinatarios. Revisa que sus correos estén bien escritos."
    if "SMTPServerDisconnected" in nombres or "connection unexpectedly closed" in texto:
        return ("El servidor de correo cerró la conexión al iniciar sesión. Casi siempre es un usuario o una "
                "contraseña incorrectos (en Gmail, la contraseña de aplicación). Revisa Configuración → Correo.")
    if nombres & {"TimeoutError", "socket.timeout", "ConnectionRefusedError", "gaierror", "OSError"} or "timed out" in texto:
        return "No se pudo conectar con el servidor de correo (red o servidor no disponible). Inténtalo más tarde."
    return "El servidor de correo rechazó el envío. Revisa Configuración → Correo; el detalle técnico está en Logs."


def _log(session: Session, subject: str, recipients: List[str], status: str, detail: str,
         html_path: str = "", tecnico: str = "") -> MailLog:
    """Guarda el resultado en mail_log con una conexión corta (toma, inserta, suelta)."""
    log = MailLog(subject=subject, recipients=", ".join(recipients),
                  status=status, html_path=html_path, detail=detail)
    session.add(log)
    session.commit()   # confirma y devuelve la conexión al pool (sin refresh: no la vuelve a tomar)
    code, level = {"sent": ("MAIL-001", "INFO"), "mockup": ("MAIL-002", "WARN")}.get(
        status, ("MAIL-003", "ERROR"))
    ref = logs.event(level, "correo.envio", code,
                     f"Asunto: {subject} · {len(recipients)} destinatario(s) · {(tecnico or detail)[:600]}")
    if status == "error":
        # Pantalla y campana: causa en lenguaje claro + referencia para buscar el detalle en Logs.
        if ref:
            log.detail = f"{detail} (Referencia: {ref})"[:1000]
            session.add(log)
            session.commit()
        from .alertas import alertar
        alertar(session, "correo_error", f"“{subject}” a {len(recipients)} destinatario(s): {detail}"
                + (f" (Referencia: {ref})" if ref else ""))
    return log


def candidatos() -> List[Tuple[str, int, str]]:
    """Servidor, puerto y seguridad GUARDADOS en la base (Configuración → Correo),
    con la alternativa de puerto si el principal falla (587 STARTTLS <-> 465 SSL).
    Respaldo: si el servidor está vacío (configuración anterior), se deduce del
    proveedor o del dominio como antes."""
    host = appsettings.get("smtp_host").strip()
    if host:
        sec = appsettings.get("smtp_security").strip().lower() or "starttls"
        port = appsettings.get_int("smtp_port") or (465 if sec == "ssl" else 587)
        return [(host, port, sec)] if sec == "plain" else _with_fallback(host, port, sec)
    return resolve_candidates(provider=appsettings.get("smtp_provider"), host="",
                              port=appsettings.get_int("smtp_port"), use_tls=True,
                              email=appsettings.get("smtp_user").strip())


def probar_conexion() -> Tuple[bool, str]:
    """Inicia sesión en el servidor configurado SIN enviar nada. (ok, mensaje claro)."""
    user = appsettings.get("smtp_user").strip()
    password = appsettings.get("smtp_password")
    if not (user and password):
        return False, "Falta el usuario o la contraseña del correo."
    cands = candidatos()
    if not cands:
        return False, "Falta el servidor SMTP."
    excs, errores = [], []
    for host, port, sec in cands:
        try:
            if sec == "ssl":
                with smtplib.SMTP_SSL(host, port, timeout=_TIMEOUT, context=ssl.create_default_context()) as s:
                    s.login(user, password)
            else:
                with smtplib.SMTP(host, port, timeout=_TIMEOUT) as s:
                    s.ehlo()
                    if sec == "starttls":
                        s.starttls(context=ssl.create_default_context())
                        s.ehlo()
                    s.login(user, password)
            logs.info("correo.prueba", "MAIL-017", f"Conexión SMTP correcta: {host}:{port} ({sec})")
            principal = cands[0]
            extra = "" if (host, port, sec) == principal else f" (con el puerto {port}; el configurado {principal[1]} no respondió)"
            return True, f"Conexión correcta con {host}: el usuario y la contraseña son válidos{extra}."
        except Exception as exc:  # noqa: BLE001
            excs.append(exc)
            errores.append(f"{host}:{port}/{sec} → {type(exc).__name__}: {exc}")
    ref = logs.warn("correo.prueba", "MAIL-018", "Prueba de conexión SMTP fallida: " + " | ".join(errores)[:600])
    return False, causa_error(excs) + (f" (Referencia: {ref})" if ref else "")


def send_email(session: Session, subject: str, recipients: List[str], html: str,
               attachments: Optional[List[Tuple[str, bytes, str]]] = None) -> MailLog:
    user = appsettings.get("smtp_user").strip()
    password = appsettings.get("smtp_password")
    sender = appsettings.get("smtp_from").strip() or user

    candidates = candidatos()

    # Sin destino de envío posible -> mockup
    if not candidates:
        return _mockup(session, subject, recipients, html,
                       "SMTP no configurado (sin proveedor ni servidor) — guardado como mockup")
    if not (user and password):
        return _mockup(session, subject, recipients, html,
                       "Falta usuario o contraseña SMTP — guardado como mockup")

    # Privacidad: con varios destinatarios, nadie ve los correos de los demás
    # (copia oculta). El encabezado "Para" muestra el remitente y la lista real
    # va solo en el sobre SMTP; los correos quedan en mail_log para auditoría.
    visible_to = recipients if len(recipients) == 1 else [sender]
    msg_str = _build_message(sender, visible_to, subject, html, attachments)

    # Soltar la conexión a la base ANTES de hablar con el servidor de correo
    # (puede tardar segundos por intento); los datos ya están en memoria.
    release(session)

    # Se registra una sola vez, fuera del bucle: si guardar el registro fallara
    # dentro del try, el except probaría el siguiente servidor y el correo saldría
    # duplicado.
    errors = []
    excs = []
    sent_via = ""
    for host, port, security in candidates:
        try:
            _send_via(host, port, security, user, password, sender, recipients, msg_str)
            sent_via = f"Enviado vía {host}:{port} ({security})"
            break
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{host}:{port}/{security} → {type(exc).__name__}: {exc}")
            excs.append(exc)

    if sent_via:
        return _log(session, subject, recipients, "sent", sent_via)
    log = _log(session, subject, recipients, "error", causa_error(excs), tecnico=" | ".join(errors))
    return log
