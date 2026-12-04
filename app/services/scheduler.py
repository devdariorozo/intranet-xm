"""Programador de tareas (APScheduler) para la notificación/mailing diario del
calendario. Se inicia con la app y corre en el mismo proceso."""

from .. import appsettings, logs

_scheduler = None


def _daily_calendar_job() -> None:
    """Arma el mailing consolidado de los eventos de HOY y lo envía/mockupea.
    Respeta el interruptor `mailing_daily_enabled` del panel: si está en false,
    el job se salta ese día sin enviar nada. Solo envía a los usuarios de
    `mailing_daily_recipients` que sigan activos (vacío = a nadie)."""
    from sqlmodel import select
    from ..database import new_session
    from ..models import User
    from .mailer import send_email

    # Refrescar settings desde la BD (el admin pudo cambiar el interruptor o los
    # destinatarios sin reiniciar). Si el contenido nuevo es inválido, se
    # conserva el snapshot vigente.
    _settings_sync_job()
    if not appsettings.get_bool("mailing_daily_enabled"):
        logs.info("correo.diario", "MAIL-010", "Pausado por configuración (mailing_daily_enabled=false)")
        return
    # H1: solo los destinatarios elegidos en Admin > Calendario, nunca "todos".
    ids = appsettings.get_ids("mailing_daily_recipients")
    if not ids:
        logs.warn("correo.diario", "MAIL-011", "Sin destinatarios configurados: no se envía")
        from .alertas import alertar
        with new_session() as s:
            alertar(s, "correo_sin_destinatarios", "Elige los destinatarios en Configuración → Correo diario o pausa el envío.", horas=20)
        return

    # Conexión corta: consulta eventos y destinatarios; send_email la suelta antes
    # de hablar con el servidor de correo y toma otra solo para guardar mail_log.
    with new_session() as session:
        events, html = build_daily_mail(session)
        if not events:
            logs.info("correo.diario", "MAIL-013", "Hoy no hay eventos en el calendario: no se envía")
            return
        recipients = [u.email for u in session.exec(
            select(User).where(User.id.in_(ids), User.is_active == True)  # noqa: E712
        ).all()]
        if not recipients:
            logs.warn("correo.diario", "MAIL-012", "Los destinatarios configurados no están activos: no se envía")
            return
        if not reservar_ejecucion(session, "correo_diario"):
            logs.info("correo.diario", "MAIL-015", "Otra instancia ya envió el correo diario hoy: no se repite")
            return
        log = send_email(session, appsettings.get("mailing_subject"), recipients, html)
        if log.status == "mockup":
            from .alertas import alertar
            alertar(session, "correo_mockup", "Configura el servidor de correo en Configuración → Correo (SMTP).", horas=20)


def reservar_ejecucion(session, tarea: str) -> bool:
    """Registra la ejecución de `tarea` para hoy. Devuelve True solo para la
    primera instancia que lo logra (índice único tarea + fecha en la base)."""
    import socket
    from sqlalchemy.exc import IntegrityError
    from ..models import Ejecucion, today
    session.add(Ejecucion(eje_tarea=tarea, eje_fecha=today(), eje_instancia=socket.gethostname()[:120]))
    try:
        session.commit()
        return True
    except IntegrityError:
        session.rollback()
        return False


def build_daily_mail(session):
    """Eventos de HOY (hora de Colombia) y el HTML del correo diario. Lo usan el
    job diario (hora configurable) y el botón "Probar correo diario ahora" (mismo contenido)."""
    from ..models import CalendarEvent, eventos_vigentes, today
    from .calendar_export import render_html_visual
    day = today()
    events = session.exec(eventos_vigentes().where(CalendarEvent.event_date == day)).all()
    title = f"Puntos de Control del día — {day.strftime('%d/%m/%Y')}"
    return events, render_html_visual(events, title)


# Cada cuánto se verifica si cambió la tabla settings (política: máximo 60 s).
SETTINGS_SYNC_SECONDS = 30


def _settings_sync_job() -> None:
    """Recarga la configuración en caliente si cambió en la base (conexión corta:
    una consulta y se suelta). Si cambió el proveedor de IA, se recrea el cliente."""
    from ..database import new_session
    from . import ai
    with new_session() as session:
        if appsettings.sync(session):
            ai.reset_client()
            reprogramar_diario()           # por si cambió la hora del correo diario
            # Valores que las plantillas guardan como globales (no se leen por request).
            from ..templating import templates
            templates.env.globals["app_name"] = appsettings.get("app_name")


def reprogramar_diario() -> bool:
    """Ajusta la hora de la tarea del correo diario a mailing_daily_hora, sin
    reiniciar. Devuelve True si la cambió."""
    if _scheduler is None:
        return False
    job = _scheduler.get_job("daily_calendar")
    h, m = appsettings.hora_diaria()
    if job is not None:
        campos = {f.name: str(f) for f in job.trigger.fields}
        if campos.get("hour") == str(h) and campos.get("minute") == str(m):
            return False
    if job is not None:
        _scheduler.reschedule_job("daily_calendar", trigger="cron", day_of_week="mon-fri", hour=h, minute=m)
    else:
        _scheduler.add_job(_daily_calendar_job, "cron", day_of_week="mon-fri", hour=h, minute=m,
                           id="daily_calendar", replace_existing=True)
    logs.info("correo.diario", "MAIL-019", f"Correo diario reprogramado: lunes a viernes a las {h:02d}:{m:02d}")
    return True


def proximo_envio():
    """Próxima ejecución programada del correo diario (None si no hay programador)."""
    job = _scheduler.get_job("daily_calendar") if _scheduler is not None else None
    return job.next_run_time if job is not None else None


def _depurar_sesiones_job() -> None:
    """Borra las sesiones cerradas hace más de 30 días (app/sesiones.py)."""
    from ..database import new_session
    from .. import sesiones
    with new_session() as s:
        n = sesiones.depurar(s)
    if n:
        logs.info("acceso.sesion", "AUTH-013", f"Depuración: {n} sesión(es) cerradas antiguas eliminadas")


def _on_job_error(event) -> None:
    logs.error("scheduler", "SYS-003", f"La tarea {event.job_id} falló: "
               f"{type(event.exception).__name__}: {str(event.exception)[:300]}")


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        _scheduler = BackgroundScheduler(timezone="America/Bogota")
        # Días laborables a la hora configurada (mailing_daily_hora, por defecto 07:30).
        h, m = appsettings.hora_diaria()
        _scheduler.add_job(_daily_calendar_job, "cron", day_of_week="mon-fri",
                           hour=h, minute=m, id="daily_calendar", replace_existing=True)
        # Respaldo de sincronización de configuración (sin reiniciar la app).
        _scheduler.add_job(_settings_sync_job, "interval", seconds=SETTINGS_SYNC_SECONDS,
                           id="settings_sync", replace_existing=True,
                           max_instances=1, coalesce=True)
        _scheduler.add_job(_depurar_sesiones_job, "cron", hour=3, minute=15, id="depurar_sesiones",
                           replace_existing=True, max_instances=1, coalesce=True)
        from apscheduler.events import EVENT_JOB_ERROR
        _scheduler.add_listener(_on_job_error, EVENT_JOB_ERROR)
        _scheduler.start()
    except Exception as exc:  # noqa: BLE001
        # Sin scheduler no sale el correo diario ni se sincroniza la configuración
        # en caliente: la app sigue sirviendo, pero debe quedar en el log.
        logs.critical("scheduler", "SYS-002", f"No se pudo iniciar ({type(exc).__name__}: "
                      f"{str(exc)[:200]}): sin correo diario ni sincronización de configuración")
        try:
            from ..database import new_session
            from .alertas import alertar
            with new_session() as s:
                alertar(s, "error_critico", "Las tareas programadas no iniciaron: no saldrá el correo diario. Revisa Logs (SYS-002).",
                        titulo="Error crítico: tareas programadas sin iniciar")
        except Exception:  # noqa: BLE001
            pass
        _scheduler = None


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
        finally:
            _scheduler = None
