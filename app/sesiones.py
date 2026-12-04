"""Sesiones de inicio del lado del servidor (tarea 1962).

Antes la sesión vivía solo en una cookie firmada que duraba 14 días: cerrar la
pestaña o el navegador no la terminaba y "Cerrar sesión" solo borraba la cookie
de ese navegador. Ahora:

- La cookie es **de sesión del navegador** (sin Max-Age) y solo lleva un
  identificador aleatorio. Aquí se guarda su huella SHA-256 (`tbl_sesion`).
- **Inactividad:** sin acciones del usuario durante `sesion_inactividad_minutos`,
  la sesión se cierra.
- **Cerrar pestañas o navegador** (`sesion_cerrar_con_navegador`): cada pestaña
  abierta envía un pulso cada `PULSO_SEGUNDOS` (static/js/sesion.js). Si no
  llega ninguno en `SIN_PULSO_SEGUNDOS`, no queda ninguna pestaña abierta
  (o el equipo se apagó o suspendió) y la sesión se cierra. Al cerrar una
  pestaña se avisa al servidor; si en `GRACIA_CIERRE_SEGUNDOS` no llega otra
  señal (otra pestaña abierta, una recarga o un clic a otra página), se cierra.
- **Cerrar sesión** la marca cerrada en el servidor: esa cookie no vuelve a servir.

El pulso no cuenta como actividad: una pestaña abierta sin uso igual vence por
inactividad.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Optional

from fastapi import Request
from sqlmodel import Session, delete

from . import appsettings, logs
from .models import SesionUsuario, now

CLAVE_SID = "sid"
CLAVE_USUARIO = "user_id"
CLAVE_MOTIVO = "_motivo_cierre"   # en request.state: por qué se cerró (para el mensaje del login)

PULSO_SEGUNDOS = 60               # cada cuánto avisa una pestaña abierta (sesion.js)
SIN_PULSO_SEGUNDOS = 180          # sin pulsos en este lapso = no hay pestañas abiertas
GRACIA_CIERRE_SEGUNDOS = 15       # al cerrar una pestaña: espera a recargas u otras pestañas
ESCRITURA_SEGUNDOS = 15           # máximo una escritura de actividad cada 15 s por sesión
RETENCION_DIAS = 30               # sesiones cerradas que se conservan (consulta y soporte)

MENSAJES = {
    "inactividad": "Tu sesión se cerró por inactividad. Ingresa de nuevo.",
    "navegador_cerrado": "Tu sesión se cerró porque cerraste la intranet o el navegador. Ingresa de nuevo.",
}


def _huella(sid: str) -> str:
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()


def abrir(request: Request, session: Session, user_id: int) -> None:
    """Crea la sesión en el servidor y la deja en la cookie (identificador nuevo
    en cada ingreso: evita la fijación de sesión)."""
    sid = secrets.token_urlsafe(32)
    ahora = now()
    session.add(SesionUsuario(
        ses_id=_huella(sid), ses_usuario_id=user_id, ses_creada_at=ahora,
        ses_actividad_at=ahora, ses_pulso_at=ahora,
        ses_ip=(request.client.host if request.client else "")[:45],
        ses_agente=(request.headers.get("user-agent") or "")[:200]))
    session.commit()
    request.session[CLAVE_USUARIO] = user_id
    request.session[CLAVE_SID] = sid


def _actual(request: Request, session: Session) -> Optional[SesionUsuario]:
    sid = request.session.get(CLAVE_SID)
    return session.get(SesionUsuario, _huella(sid)) if sid else None


def _olvidar(request: Request) -> None:
    request.session.pop(CLAVE_USUARIO, None)
    request.session.pop(CLAVE_SID, None)


def _cerrar(session: Session, ses: SesionUsuario, motivo: str) -> None:
    if ses.ses_cerrada_at is None:
        ses.ses_cerrada_at = now()
        ses.ses_motivo = motivo
        session.add(ses)
        session.commit()
        codigo = {"salida": "AUTH-010", "inactividad": "AUTH-011",
                  "navegador_cerrado": "AUTH-012"}.get(motivo, "AUTH-013")
        logs.info("acceso.sesion", codigo, f"Usuario {ses.ses_usuario_id}: sesión cerrada ({motivo})")


def cerrar(request: Request, session: Session, motivo: str = "salida") -> None:
    """Cierra la sesión actual en el servidor y en la cookie."""
    ses = _actual(request, session)
    if ses is not None:
        _cerrar(session, ses, motivo)
    _olvidar(request)


def _motivo_vencida(ses: SesionUsuario, ahora) -> Optional[str]:
    if ses.ses_cerrada_at is not None:
        return ses.ses_motivo or "salida"
    if ahora - ses.ses_actividad_at > timedelta(minutes=appsettings.get_int("sesion_inactividad_minutos")):
        return "inactividad"
    if appsettings.get_bool("sesion_cerrar_con_navegador"):
        if ahora - ses.ses_pulso_at > timedelta(seconds=SIN_PULSO_SEGUNDOS):
            return "navegador_cerrado"
        p = ses.ses_cierre_pendiente_at
        if p is not None and p >= ses.ses_pulso_at and ahora - p > timedelta(seconds=GRACIA_CIERRE_SEGUNDOS):
            return "navegador_cerrado"
    return None


def validar(request: Request, session: Session, actividad: bool = True) -> Optional[int]:
    """Id del usuario si la sesión sigue vigente; si no, la cierra y devuelve None.

    `actividad=True` (una acción del usuario) renueva la inactividad y el pulso;
    `False` (el pulso de una pestaña) solo renueva el pulso."""
    uid = request.session.get(CLAVE_USUARIO)
    if not uid:
        return None
    ses = _actual(request, session)
    if ses is None or ses.ses_usuario_id != uid:
        _olvidar(request)                       # cookie de antes de esta versión o ajena
        return None
    ahora = now()
    motivo = _motivo_vencida(ses, ahora)
    if motivo:
        _cerrar(session, ses, motivo)
        _olvidar(request)
        setattr(request.state, CLAVE_MOTIVO, motivo)
        return None
    cambio = False
    if ses.ses_cierre_pendiente_at is not None:
        ses.ses_cierre_pendiente_at = None      # sigue abierta: fue una recarga, otra página u otra pestaña
        cambio = True
    if (ahora - ses.ses_pulso_at).total_seconds() >= ESCRITURA_SEGUNDOS:
        ses.ses_pulso_at = ahora
        cambio = True
    if actividad and (ahora - ses.ses_actividad_at).total_seconds() >= ESCRITURA_SEGUNDOS:
        ses.ses_actividad_at = ahora
        cambio = True
    if cambio:
        session.add(ses)
        session.commit()
    return uid


def pestana_cerrada(request: Request, session: Session) -> None:
    """Una pestaña avisó que se cerró (o que navegó a otra página): queda
    pendiente; cualquier señal en los próximos segundos la anula."""
    ses = _actual(request, session)
    if ses is not None and ses.ses_cerrada_at is None and appsettings.get_bool("sesion_cerrar_con_navegador"):
        ses.ses_cierre_pendiente_at = now()
        session.add(ses)
        session.commit()


def cerrar_de_usuario(session: Session, user_id: int, motivo: str = "usuario_inactivo") -> int:
    """Cierra todas las sesiones abiertas de un usuario (desactivado, eliminado o
    con contraseña restablecida). Devuelve cuántas cerró."""
    from sqlmodel import select
    abiertas = session.exec(select(SesionUsuario).where(SesionUsuario.ses_usuario_id == user_id,
                                                        SesionUsuario.ses_cerrada_at == None)).all()  # noqa: E711
    for s in abiertas:
        _cerrar(session, s, motivo)
    return len(abiertas)


def depurar(session: Session) -> int:
    """Borra las sesiones cerradas hace más de RETENCION_DIAS (tarea programada)."""
    limite = now() - timedelta(days=RETENCION_DIAS)
    r = session.exec(delete(SesionUsuario).where(SesionUsuario.ses_cerrada_at != None,  # noqa: E711
                                                 SesionUsuario.ses_cerrada_at < limite))
    session.commit()
    return r.rowcount or 0
