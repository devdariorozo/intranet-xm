"""Panel operativo (Control → Panel): cómo está la intranet HOY.

Responsabilidad única: reunir indicadores de operación (actividad de usuarios,
agenda, correo diario, base de conocimiento y errores del día). El consumo de IA
tiene su propio tablero (services/ai_metrics.py); aquí solo va un indicador.

Fuentes: users.last_seen_at (conectados ahora), inicios de sesión del log
(AUTH-005), mensajes al asistente (chat_messages), envíos (mail_log), hitos
(calendar_events) y errores del día (logs).
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta

from sqlmodel import Session, select

from .. import appsettings, logs, permisos
from ..models import (CalendarEvent, ChatMessage, KBChunk, MailLog, User, documentos_vigentes,
                      eventos_vigentes, now, today)
from . import ai_metrics

DIAS = 14                    # ventana de las gráficas
EN_LINEA_MIN = 15            # "conectado ahora" = actividad en los últimos 15 minutos
_USUARIO = re.compile(r"Usuario (\d+) inició sesión")


def _proximo_envio_diario(ahora: datetime) -> datetime:
    """Siguiente día hábil (lunes a viernes) a la hora configurada (mailing_daily_hora)."""
    h, m = appsettings.hora_diaria()
    d = ahora.replace(hour=h, minute=m, second=0, microsecond=0)
    if d <= ahora:
        d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _duracion(minutos: float) -> str:
    m = int(round(minutos))
    if m < 1:
        return "menos de 1 min"
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def resumen(session: Session) -> dict:
    ahora, hoy = now(), today()
    dias = [hoy - timedelta(days=DIAS - 1 - i) for i in range(DIAS)]
    desde = datetime.combine(dias[0], datetime.min.time())

    # --- Actividad de usuarios -------------------------------------------------
    usuarios = session.exec(select(User).where(User.deleted_at == None)).all()  # noqa: E711
    por_id = {u.id: u for u in usuarios}
    activos = [u for u in usuarios if u.is_active]
    ingresos = logs.eventos("AUTH-005", DIAS)
    ingresos_dia = Counter(r["dia"] for r in ingresos)
    primer_ingreso_hoy: dict = {}
    for r in ingresos:
        m = _USUARIO.search(r["message"])
        if m and r["dia"] == hoy:
            uid, hora = int(m.group(1)), r["ts"][11:19]
            if uid not in primer_ingreso_hoy or hora < primer_ingreso_hoy[uid]:
                primer_ingreso_hoy[uid] = hora
    limite_linea = ahora - timedelta(minutes=EN_LINEA_MIN)
    hoy_activos = []
    for u in activos:
        if not u.last_seen_at or u.last_seen_at.date() != hoy:
            continue
        inicio = primer_ingreso_hoy.get(u.id)
        inicio_dt = datetime.combine(hoy, datetime.strptime(inicio, "%H:%M:%S").time()) if inicio else None
        minutos = (u.last_seen_at - inicio_dt).total_seconds() / 60 if inicio_dt and u.last_seen_at > inicio_dt else 0
        hoy_activos.append({
            "nombre": u.full_name or u.email, "rol": permisos.nombre(u.rol_id),
            "en_linea": u.last_seen_at >= limite_linea,
            "hace": _duracion((ahora - u.last_seen_at).total_seconds() / 60),
            "inicio": inicio[:5] if inicio else None,
            "tiempo": _duracion(minutos) if inicio_dt else "—",
            "ultima": u.last_seen_at,
        })
    hoy_activos.sort(key=lambda x: x["ultima"], reverse=True)         # más reciente primero
    mensajes = session.exec(select(ChatMessage.created_at).where(ChatMessage.role == "user",
                                                                 ChatMessage.created_at >= desde)).all()
    mensajes_dia = Counter(c.date() for c in mensajes)

    # --- Agenda: hoy y los próximos 14 días (lo más cercano primero) -------------
    fin = hoy + timedelta(days=DIAS - 1)
    eventos = session.exec(eventos_vigentes().where(CalendarEvent.event_date >= hoy,
                                                    CalendarEvent.event_date <= fin)
                           .order_by(CalendarEvent.event_date, CalendarEvent.event_time)).all()
    agenda_dias = [hoy + timedelta(days=i) for i in range(DIAS)]
    hitos_dia = Counter(e.event_date for e in eventos)

    # --- Correo diario y envíos ---------------------------------------------------
    ids = appsettings.get_ids("mailing_daily_recipients")
    destinatarios = len(session.exec(select(User.id).where(User.id.in_(ids), User.is_active == True)).all()) if ids else 0  # noqa: E712
    asunto = appsettings.get("mailing_subject")
    envios = session.exec(select(MailLog).where(MailLog.created_at >= desde)
                          .order_by(MailLog.created_at.desc(), MailLog.id.desc())).all()
    envios_dia = Counter(m.created_at.date() for m in envios)
    enviados = sum(1 for m in envios if m.status == "sent")
    diarios = [m for m in envios if m.subject == asunto]
    correo = {"encendido": appsettings.get_bool("mailing_daily_enabled"), "destinatarios": destinatarios,
              "hora": appsettings.get("mailing_daily_hora"),
              "proximo": _proximo_envio_diario(ahora), "ultimos": diarios[:5],
              "total": len(envios), "enviados": enviados,
              "errores": sum(1 for m in envios if m.status == "error"),
              "exito": round(enviados / len(envios) * 100) if envios else None}

    # --- Base de conocimiento -----------------------------------------------------
    docs = session.exec(documentos_vigentes()).all()
    sin_emb = []
    for d in docs:
        huellas = session.exec(select(KBChunk.embedding).where(KBChunk.document_id == d.id)).all()
        if huellas and not any((h or "").strip() for h in huellas):
            sin_emb.append(d)

    ia = ai_metrics.resumen(session, dias=1, top=0)["kpi"]
    return {
        "hoy": hoy,
        "kpi": {"en_linea": sum(1 for x in hoy_activos if x["en_linea"]), "activos_hoy": len(hoy_activos),
                "ingresos_hoy": ingresos_dia.get(hoy, 0), "usuarios_activos": len(activos),
                "hitos_hoy": hitos_dia.get(hoy, 0), "hitos_semana": sum(hitos_dia.get(hoy + timedelta(days=i), 0) for i in range(7))},
        "actividad": {"labels": [d.strftime("%d/%m") for d in dias],
                      "ingresos": [ingresos_dia.get(d, 0) for d in dias],
                      "mensajes": [mensajes_dia.get(d, 0) for d in dias],
                      "correos": [envios_dia.get(d, 0) for d in dias]},
        "hoy_activos": hoy_activos,
        "agenda": {"hoy": [e for e in eventos if e.event_date == hoy],
                   "proximos": [e for e in eventos if e.event_date != hoy],
                   "por_dia": [{"label": d.strftime("%d/%m"), "dia": d.strftime("%a"), "n": hitos_dia.get(d, 0)} for d in agenda_dias]},
        "correo": correo,
        "kb": {"documentos": len(docs), "sin_embeddings": sin_emb},
        "errores": logs.resumen(hoy, levels={"ERROR", "CRITICAL"}, top=3),
        "ia": {"tokens_mes": ia["tokens_mes"], "costo_mes": ia["costo_mes"], "proveedor": ai_metrics.proveedor()},
        "usuarios_por_id": por_id,
    }
