"""Páginas para colaboradores: home, calendario y asistente IA."""
import calendar as _cal
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import StreamingResponse, Response, HTMLResponse
from sqlmodel import Session, select

from .. import appsettings, logs
from ..auth import permiso, require_user
from ..database import get_session, release
from ..models import (
    User, CalendarEvent, ChatSuggestion, ChatMessage, eventos_vigentes,
)
from ..services import ai
from ..services.holidays_co import holiday_name
from ..templating import render

router = APIRouter()

# Tamaño máximo del documento adjunto al asistente (se ignora si lo supera)


@router.get("/")
def home(request: Request, user: User = Depends(require_user),
         session: Session = Depends(get_session)):
    today = date.today()
    week_end = today + timedelta(days=7)
    events = session.exec(eventos_vigentes().where(
        CalendarEvent.event_date >= today, CalendarEvent.event_date <= week_end
    ).order_by(CalendarEvent.event_date)).all()
    events_today = [e for e in events if e.event_date == today]
    events_week = [e for e in events if e.event_date != today]
    return render(request, "home.html", user=user,
                  events_today=events_today, events_week=events_week)


# --------------------------------------------------------------------------- #
# Calendario
# --------------------------------------------------------------------------- #
@router.get("/calendario")
def calendar_view(request: Request, year: int | None = None, month: int | None = None,
                  user: User = Depends(permiso("calendario", "ver")), session: Session = Depends(get_session)):
    today = date.today()
    year = year or today.year
    month = month or today.month

    first_weekday, days_in_month = _cal.monthrange(year, month)  # 0=lunes
    events = session.exec(eventos_vigentes().where(
        CalendarEvent.event_date >= date(year, month, 1),
        CalendarEvent.event_date <= date(year, month, days_in_month),
    )).all()
    by_day: dict[int, list[CalendarEvent]] = {}
    for e in events:
        by_day.setdefault(e.event_date.day, []).append(e)

    # Semanas L-V (5 columnas)
    weeks, week, dow = [], [], 0
    # Rellena hasta el primer día (solo días laborables)
    lead = first_weekday if first_weekday < 5 else 0
    for _ in range(lead):
        week.append(None)
        dow += 1
    for d in range(1, days_in_month + 1):
        wd = _cal.weekday(year, month, d)
        if wd >= 5:  # sáb/dom se omiten en la vista L-V
            continue
        cell = {
            "day": d,
            "events": by_day.get(d, []),
            "holiday": holiday_name(date(year, month, d)),
            "is_today": (date(year, month, d) == today),
        }
        week.append(cell)
        dow += 1
        if len(week) == 5:
            weeks.append(week)
            week = []
    if week:
        while len(week) < 5:
            week.append(None)
        weeks.append(week)

    prev_month = (month - 1) or 12
    prev_year = year - 1 if month == 1 else year
    next_month = 1 if month == 12 else month + 1
    next_year = year + 1 if month == 12 else year

    return render(request, "calendar.html", user=user, weeks=weeks,
                  year=year, month=month, month_name=_MONTHS[month],
                  prev_year=prev_year, prev_month=prev_month,
                  next_year=next_year, next_month=next_month)


@router.get("/calendario/html")
def calendar_html(year: int | None = None, month: int | None = None,
                  user: User = Depends(permiso("calendario", "ver")), session: Session = Depends(get_session)):
    """Calendario mensual en HTML, a pantalla completa, accesible para todos los
    usuarios (se abre en una pestaña aparte desde el módulo de calendario)."""
    from ..models import now
    from ..services.calendar_export import render_html_month
    ref = now().date()
    y = year or ref.year
    m = month or ref.month
    first = date(y, m, 1)
    last = date(y + (m // 12), (m % 12) + 1, 1) - timedelta(days=1)
    events = session.exec(
        eventos_vigentes().where(CalendarEvent.event_date >= first,
                                    CalendarEvent.event_date <= last)
        .order_by(CalendarEvent.event_date)).all()
    return HTMLResponse(render_html_month(events, y, m))


# --------------------------------------------------------------------------- #
# Calendario público (tarea 1962): solo lectura, sin iniciar sesión, para el
# cliente externo. Aprobado por el Coordinador de Desarrollo el 03/12/2026.
# --------------------------------------------------------------------------- #
_PUBLICO_LIMITE = 60                      # peticiones por minuto por IP
_publico_visitas: dict = {}


def _publico_permitido(ip: str) -> bool:
    """Límite básico por IP (en memoria, por réplica)."""
    import time
    ahora = time.monotonic()
    ventana = [t for t in _publico_visitas.get(ip, []) if ahora - t < 60]
    if len(ventana) >= _PUBLICO_LIMITE:
        _publico_visitas[ip] = ventana
        return False
    ventana.append(ahora)
    _publico_visitas[ip] = ventana
    if len(_publico_visitas) > 5000:      # no crecer sin control
        _publico_visitas.clear()
    return True


def clave_publica_valida(clave: str) -> bool:
    import hmac
    real = appsettings.get("calendario_publico_clave") or ""
    return bool(real) and appsettings.get_bool("calendario_publico_activo") and \
        hmac.compare_digest(clave.encode("utf-8"), real.encode("utf-8"))


@router.get("/calendario/publico/{clave}", include_in_schema=False)
def calendario_publico(request: Request, clave: str, year: int | None = None, month: int | None = None,
                       vista: str = "mes", session: Session = Depends(get_session)):
    """Calendario de solo lectura para quien tenga el enlace: mes en cuadrícula o
    lista. Sin menú, sin datos de usuarios y sin acciones. Enlace desactivado o
    clave inválida = 404 genérico."""
    from html import escape
    from urllib.parse import urlencode
    from ..models import now
    from ..services.calendar_export import render_html, render_html_month
    cab = {"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store",
           "Referrer-Policy": "no-referrer"}
    ip = request.client.host if request.client else ""
    if not _publico_permitido(ip):
        return HTMLResponse("Demasiadas solicitudes. Intenta de nuevo en un minuto.", status_code=429, headers=cab)
    if not clave_publica_valida(clave):
        return HTMLResponse("No encontrado", status_code=404, headers=cab)
    ref = now().date()
    y = year if year and 2000 <= year <= 2100 else ref.year
    m = month if month and 1 <= month <= 12 else ref.month
    vista = "lista" if vista == "lista" else "mes"
    first = date(y, m, 1)
    last = date(y + (m // 12), (m % 12) + 1, 1) - timedelta(days=1)
    events = session.exec(
        eventos_vigentes().where(CalendarEvent.event_date >= first, CalendarEvent.event_date <= last)
        .order_by(CalendarEvent.event_date, CalendarEvent.event_time)).all()
    py, pm = (y - 1, 12) if m == 1 else (y, m - 1)
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)

    def url(yy, mm, vv):
        return f"/calendario/publico/{escape(clave)}?" + urlencode({"year": yy, "month": mm, "vista": vv})
    btn = ("display:inline-block;padding:6px 12px;border:1px solid #e6e2e2;border-radius:8px;"
           "color:#1f2937;text-decoration:none;font-size:13px;margin:0 6px 6px 0;background:#fff;")
    activo = btn + "background:#ca272e;color:#fff;border-color:#ca272e;"
    nav = (f"<nav aria-label='Navegación del calendario' style='margin:0 0 12px;'>"
           f"<a style='{btn}' href='{url(py, pm, vista)}'>← {_MONTHS[pm]}</a>"
           f"<a style='{btn}' href='{url(ref.year, ref.month, vista)}'>Hoy</a>"
           f"<a style='{btn}' href='{url(ny, nm, vista)}'>{_MONTHS[nm]} →</a>"
           f"<span style='display:inline-block;width:12px;'></span>"
           f"<a style='{activo if vista == 'mes' else btn}' href='{url(y, m, 'mes')}'>Mes</a>"
           f"<a style='{activo if vista == 'lista' else btn}' href='{url(y, m, 'lista')}'>Lista</a>"
           f"</nav>")
    if vista == "lista":
        html = render_html(events, f"Calendario — {_MONTHS[m]} {y}", cabecera_html=nav)
    else:
        html = render_html_month(events, y, m, cabecera_html=nav)
    html = html.replace("<head>", "<head><meta name='robots' content='noindex, nofollow'>"
                        f"<title>Calendario {_MONTHS[m]} {y} · {escape(appsettings.get('app_name') or '')}</title>", 1)
    return HTMLResponse(html, headers=cab)


_MONTHS = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio",
           "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]


# --------------------------------------------------------------------------- #
# Asistente (chat)
# --------------------------------------------------------------------------- #
@router.get("/asistente")
def assistant_view(request: Request, user: User = Depends(permiso("asistente", "ver")),
                   session: Session = Depends(get_session)):
    suggestions = session.exec(
        select(ChatSuggestion).where(ChatSuggestion.is_active == True)  # noqa: E712
        .order_by(ChatSuggestion.order)
    ).all()
    used = ai.month_token_total(session, user.id)
    kb_reinicio = ai.reiniciar_si_cambio_kb(session, user.id)
    history = session.exec(
        select(ChatMessage).where(ChatMessage.user_id == user.id)
        .order_by(ChatMessage.created_at)
    ).all()[-20:]
    from ..services.documents import etiqueta, max_bytes, tipos
    exts = tipos("asistente_adjunto_tipos")
    return render(request, "assistant.html", user=user, suggestions=suggestions,
                  token_used=used, history=history, ai_enabled=ai.ai_enabled(session), kb_reinicio=kb_reinicio,
                  ai_access=user.ai_access, adjunto_ext=",".join(exts),
                  adjunto_label=etiqueta(exts), adjunto_max=max_bytes("asistente_adjunto_max_mb"),
                  **ai.reglas_mensaje())


@router.post("/asistente/limpiar")
def assistant_clear(user: User = Depends(permiso("asistente", "ver")), session: Session = Depends(get_session)):
    from fastapi.responses import RedirectResponse
    for m in session.exec(select(ChatMessage).where(ChatMessage.user_id == user.id)).all():
        session.delete(m)
    session.commit()
    return RedirectResponse("/asistente", status_code=303)


@router.post("/asistente/descargar")
def assistant_download(text: str = Form(""), user: User = Depends(permiso("asistente", "ver"))):
    """Descarga una respuesta del asistente como PDF (para entregar actas/resultados)."""
    from ..services.calendar_export import answer_to_pdf
    pdf = answer_to_pdf(text or "")
    if not pdf:
        return Response("No se pudo generar el PDF.", media_type="text/plain", status_code=500)
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": "attachment; filename=respuesta_asistente.pdf"})


@router.post("/asistente/stream")
def assistant_stream(message: str = Form(""), mode: str = Form("ask"),
                     file: UploadFile = File(None),
                     user: User = Depends(permiso("asistente", "ver")), session: Session = Depends(get_session)):
    """Respuesta en streaming (text/plain). El bloque final tras \\x1f son las fuentes.

    Acepta un archivo adjunto opcional (Word/PDF): su texto se inyecta como
    contexto para responder sobre él.
    """
    from ..services.documents import etiqueta, extract_text, is_allowed, max_bytes, tipos
    ALLOWED_LABEL = etiqueta(tipos("asistente_adjunto_tipos"))
    _ASSIST_MAX_FILE = max_bytes("asistente_adjunto_max_mb")

    user_message = (message or "").strip()
    has_file = file is not None and bool(file.filename)

    if not user_message and not has_file:
        def empty():
            yield "Escribe una pregunta o adjunta un documento (Word/PDF)."
        return StreamingResponse(empty(), media_type="text/plain; charset=utf-8")

    # Reglas de largo y de Mejorar riesgo (iguales a las de la pantalla), sin llamar a la IA.
    motivo = ai.validar_mensaje(user_message, mode, has_file)
    if motivo:
        def invalido():
            yield motivo
        return StreamingResponse(invalido(), media_type="text/plain; charset=utf-8")

    # Restringir el tipo de archivo adjunto ANTES de procesarlo (no gasta tokens).
    if has_file and not is_allowed(file.filename, "asistente_adjunto_tipos"):
        def bad_type():
            yield f"Tipo de archivo no permitido. Solo se aceptan: {ALLOWED_LABEL}."
        return StreamingResponse(bad_type(), media_type="text/plain; charset=utf-8")

    # Documento adjunto -> contexto adicional para la IA. La pantalla ya valida
    # tipo y tamaño antes de enviar; aquí se repite (nunca se confía en el
    # navegador) y un archivo inválido se rechaza SIN llamar a la IA.
    doc_name = ""
    doc_context = ""
    if has_file:
        from ..services.documents import firma_valida
        doc_name = file.filename or "documento"
        raw = file.file.read(_ASSIST_MAX_FILE + 1)
        rechazo = ""
        if not raw:
            rechazo = "El documento adjunto está vacío."
        elif len(raw) > _ASSIST_MAX_FILE:
            rechazo = f"El documento supera el máximo de {_ASSIST_MAX_FILE // (1024 * 1024)} MB."
        elif not firma_valida(doc_name, raw):
            rechazo = f"El archivo no es un {ALLOWED_LABEL} válido (puede estar dañado o tener otra extensión)."
        if rechazo:
            def rechazado():
                yield rechazo
            return StreamingResponse(rechazado(), media_type="text/plain; charset=utf-8")
        try:
            text = extract_text(doc_name, raw).strip()
            if text:
                if len(text) > 60000:
                    text = text[:60000] + "\n…[documento truncado por tamaño]"
                doc_context = text
        except Exception:
            doc_context = ""

    # Mensaje visible que se guarda en el historial (sin volcar el documento entero)
    display = user_message or f"[Documento adjunto: {doc_name}]"
    if mode == "risk" and user_message:
        display = "Mejorar riesgo: " + user_message        # el historial muestra la etiqueta

    question = user_message
    if mode == "risk":
        question = ("Mejorar riesgo: " + user_message) if user_message else "Mejorar riesgo del documento adjunto"

    # H2: la búsqueda en la base de conocimiento (embeddings) usa solo lo que el
    # usuario escribió; el adjunto completo va al modelo de chat, no al de
    # embeddings (límite de 8.192 tokens -> fallaba y cargaba el modelo local).
    search_query = question if user_message else ""

    if doc_context:
        header = f"[Documento adjunto: {doc_name}]\n\n{doc_context}"
        if question.strip():
            question = header + "\n\n[Consulta del usuario]\n" + question
        else:
            question = (header + "\n\n[Consulta del usuario]\n"
                        "Redacta un resumen y un esquema de acta general del documento anterior.")
    elif has_file and not user_message:
        # Se adjuntó un archivo pero no se pudo extraer texto utilizable: avisar SIN
        # llamar a la IA (así no se consumen tokens por un documento ilegible).
        def unreadable():
            yield ("No pude leer el documento adjunto. Sube un PDF o Word con texto "
                   "seleccionable (no imágenes escaneadas, video, audio ni hojas de cálculo).")
        return StreamingResponse(unreadable(), media_type="text/plain; charset=utf-8")

    # Permiso de IA por usuario (el admin puede desactivarlo)
    if not user.ai_access:
        def denied():
            yield ("Tu acceso al asistente de IA está desactivado. "
                   "Contacta a un administrador si necesitas habilitarlo.")
        return StreamingResponse(denied(), media_type="text/plain; charset=utf-8")

    # Si la base de conocimiento cambió mientras la pantalla estaba abierta, la
    # conversación anterior no se usa como contexto (se reinicia).
    ai.reiniciar_si_cambio_kb(session, user.id)
    # Persiste el mensaje del usuario
    session.add(ChatMessage(user_id=user.id, role="user", content=display))
    session.commit()

    if ai.over_monthly_limit(session, user.id):
        text = ai.aviso_tope(session, user, "asistente")

        def limited():
            yield text
            session.add(ChatMessage(user_id=user.id, role="assistant", content=text))
            session.commit()
        return StreamingResponse(limited(), media_type="text/plain; charset=utf-8")

    system_prompt = appsettings.get("chat_system_prompt")

    # Si el usuario adjuntó un documento legible, permite usar SU contenido como
    # fuente para esta consulta (el prompt base restringe a la base de conocimiento,
    # pero el adjunto es una fuente válida puntual: resumir, extraer, redactar acta…).
    if doc_context:
        base_sp = system_prompt
        system_prompt = base_sp + (
            "\n\nEXCEPCIÓN POR ADJUNTO: El usuario adjuntó un documento dentro de su "
            "mensaje. Para esta consulta, usa el CONTENIDO de ese documento adjunto como "
            "fuente válida (resúmelo, extrae o redacta a partir de él) aunque no forme "
            "parte de la base de conocimiento. Cuando trabajes sobre el adjunto, cita "
            "'Fuente: documento adjunto' en lugar de pedir validación a la VMO."
        )

    # Historial reciente para contexto (breve: menos tokens = respuesta más rápida)
    hist_rows = session.exec(
        select(ChatMessage).where(ChatMessage.user_id == user.id).order_by(ChatMessage.created_at)
    ).all()[-5:-1]
    history = [{"role": m.role, "content": m.content} for m in hist_rows]
    # Datos de la petición ya en memoria: soltar la conexión. answer_stream toma una
    # corta para buscar en la base de conocimiento y la suelta antes de llamar a la IA;
    # al final se toma otra solo para guardar la respuesta.
    release(session)

    def gen():
        collected = []
        sources = []
        final = ""
        try:
            if mode == "risk" and user_message:
                text, srcs = ai.improve_risk(session, user.id, user_message)
                sources = srcs
                for word in text.split(" "):
                    collected.append(word)
                    yield word + " "
                final = " ".join(collected)
            else:
                for piece in ai.answer_stream(session, user.id, question, history=history,
                                              system_prompt=system_prompt,
                                              search_query=search_query):
                    if isinstance(piece, dict):
                        sources = piece.get("sources", [])
                        final = piece.get("text", "".join(collected))
                        break
                    collected.append(piece)
                    yield piece
                else:
                    final = "".join(collected)
        except Exception as exc:  # noqa: BLE001
            # El detalle técnico queda solo en el log (Grafana / Control → Logs); al
            # usuario, en cualquier ambiente, un mensaje claro con la referencia.
            ref = logs.error("ia.chat", "IA-001", f"Usuario {user.id}, modo {mode}: "
                             f"{type(exc).__name__}: {str(exc)[:300]}")
            msg = "⚠️ " + ai.reportar_falla(exc, f"chat del asistente (modo {mode})", ref)
            final = (final + "\n\n" + msg) if final else msg
            yield ("\n\n" if collected else "") + msg
        # Persiste la respuesta y emite las fuentes al final
        try:
            session.add(ChatMessage(user_id=user.id, role="assistant",
                                    content=final or "(sin respuesta)", sources=" · ".join(sources)))
            session.commit()
        except Exception:
            pass
        if sources:
            yield "\x1f" + " · ".join(sources)

    return StreamingResponse(
        gen(), media_type="text/plain; charset=utf-8",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"})
