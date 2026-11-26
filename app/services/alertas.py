"""Alertas del sistema en la campana (notificaciones in-app).

Responsabilidad única: avisar a quienes administran la intranet cuando pasa algo
que requiere acción, para que no tengan que entrar a buscarlo. Destinatarios:
usuarios activos cuyo rol tiene el permiso del Panel (`admin_panel:ver`); el
Superadministrador lo tiene siempre.

Cada alerta se deduplica: si el mismo título ya se avisó a esa persona en las
últimas `horas`, no se repite. Nunca lanza excepción: una alerta que falla no
debe romper la operación que la originó (queda en el log).
"""
from __future__ import annotations

from datetime import timedelta
from typing import Optional

from sqlmodel import Session, select

from .. import logs, permisos
from ..models import Notification, User, now

# Tipos de alerta: título base y enlace de la pantalla donde se resuelve.
TIPOS = {
    "correo_error": ("Falló un envío de correo", "/admin/calendario"),
    "correo_mockup": ("El correo diario no se envió: SMTP sin configurar", "/admin/configuracion"),
    "correo_sin_destinatarios": ("El correo diario está encendido pero no tiene destinatarios", "/admin/configuracion#correo-diario"),
    "ia_gasto": ("Un usuario superó la alerta de gasto de IA", "/admin/ia"),
    "ia_tope": ("Un usuario llegó a su tope mensual de tokens", "/admin/ia"),
    "ia_proveedor": ("El proveedor de IA está fallando", "/admin/configuracion#ia"),
    "kb_sin_embeddings": ("Documento cargado sin búsqueda completa", "/admin/kb"),
    "login_bloqueo": ("Cuenta bloqueada por intentos fallidos", "/admin/usuarios"),
    "error_critico": ("Error en la intranet", "/admin/logs?nivel=ERROR&nivel=CRITICAL"),
}


def destinatarios(session: Session) -> list:
    permisos.load(session)       # también desde tareas programadas, sin petición web
    usuarios = session.exec(select(User).where(User.is_active == True,  # noqa: E712
                                               User.deleted_at == None)).all()  # noqa: E711
    return [u for u in usuarios if permisos.tiene(u, "admin_panel", "ver")]


def alertar(session: Session, tipo: str, detalle: str = "", titulo: Optional[str] = None,
            horas: int = 6) -> int:
    """Crea la alerta para cada destinatario (si no se repitió en `horas`).
    Devuelve cuántas creó."""
    try:
        base, link = TIPOS[tipo]
        titulo = (titulo or base)[:200]
        desde = now() - timedelta(hours=horas)
        n = 0
        for u in destinatarios(session):
            ya = session.exec(select(Notification.id).where(
                Notification.user_id == u.id, Notification.title == titulo,
                Notification.created_at >= desde)).first()
            if ya:
                continue
            session.add(Notification(user_id=u.id, title=titulo, body=detalle[:1000], link=link))
            n += 1
        if n:
            session.commit()
        return n
    except Exception as exc:  # noqa: BLE001
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        logs.error("alertas", "SYS-003", f"No se pudo crear la alerta {tipo}: {type(exc).__name__}: {str(exc)[:200]}")
        return 0
