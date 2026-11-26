# Mailing del calendario

En **Calendario y mailing → Correo del calendario** hay dos envíos distintos: el **correo diario** (eventos de hoy, automático L–V a una lista fija configurada en Configuración → Correo diario; botón **Enviar correo diario** para enviarlo ya) y el **envío puntual del calendario (rango de fechas)**, cuyos destinatarios se eligen en el momento y no se guardan.

Envío del calendario por correo: **manual** (quien tiene el permiso elige rango, formato y destinatarios) y **automático diario** (a la hora configurada en `mailing_daily_hora`, por defecto 07:30, lunes a viernes). El envío técnico está en [Correo-SMTP.md](Correo-SMTP.md).

## Envío manual

`POST /admin/calendario/mailing` (permiso `admin_calendario:editar`). Para evitar el doble clic, un envío idéntico se bloquea durante `mailing_repetir_segundos` (por defecto 60; 0 = sin bloqueo; Configuración → Límites de uso).

| Campo | Regla |
|---|---|
| `start` / `end` | Rango de fechas; al menos una. Asunto por defecto: "Calendario XM ISA — {rango}" |
| Destinatarios | `to_all` = todos los usuarios activos; si no, los `recipient_ids` seleccionados (solo activos). Sin ninguno → error |
| `fmt` | `html` (texto simple), `html_visual` (tabla visual), `html_month` (mes completo de la fecha "desde") o `pdf` (adjunto `calendario_xm_isa.pdf`) |
| `subject`, `note` | Asunto y nota opcionales |
| Adjuntos | Tipos de `mailing_adjuntos_tipos`; máximo `mailing_adjuntos_max_archivos` archivos (por defecto 5), `mailing_adjuntos_max_mb` cada uno (10 MB) y `mailing_adjuntos_total_mb` en total (15 MB). Se cambian en Configuración → Archivos adjuntos |

Si el rango es de **un solo día**, además crea una notificación in-app "Puntos de Control de día (dd-mm)" para cada destinatario.

`GET /admin/calendario/preview?start=&end=&fmt=&note=` muestra en otra pestaña cómo se verá el correo.

Plantillas: `app/services/calendar_export.py` (`render_html`, `render_html_visual`, `render_html_month`, `render_pdf` con reportlab).

## Envío automático diario

`app/services/scheduler.py` · APScheduler `BackgroundScheduler` en zona `America/Bogota`, job `daily_calendar`, lunes a viernes a la hora de `mailing_daily_hora` (por defecto `07:30`; ver [Hora del correo diario](#hora-del-correo-diario-configurable-desde-el-25112026)).

1. Recarga `settings` desde la base si cambió (el interruptor, la hora o los destinatarios se cambian sin reiniciar).
2. Si `mailing_daily_enabled` es `false`, no envía nada.
3. Si `mailing_daily_recipients` está vacío, no envía nada (lo deja en el log).
4. Toma los eventos de **hoy**; si no hay, no envía.
5. Envía el HTML visual "Puntos de Control del día — dd/mm/aaaa" con el asunto `mailing_subject` **solo a los usuarios de `mailing_daily_recipients` que sigan activos**.

- Interruptor: `POST /admin/configuracion/correo-diario/interruptor` invierte `mailing_daily_enabled` y responde JSON si la llamada es por `fetch` (permiso `admin_correo_diario:editar`).
- Hora, asunto y destinatarios: Configuración → Correo diario (`POST /admin/configuracion/correo-diario`, mismo permiso). Guarda los ids en `mailing_daily_recipients`; descarta los que no existan o estén inactivos. Ninguno marcado = no se envía a nadie.

## Observaciones

- **Corregido (DevTeam 1837, H1):** hasta noviembre de 2026 el envío diario iba a todos los usuarios activos, sin importar la selección (reporte del cliente del 21/10/2026). Ahora usa `mailing_daily_recipients`, que arranca vacío: tras desplegar, el administrador debe elegir los destinatarios antes de activar el interruptor.
- El envío diario no crea notificaciones in-app (el manual de un día sí).
- **Enviar correo diario** (Calendario y mailing, en el resumen del correo diario; `POST /admin/calendario/mailing-diario/probar`, permiso `admin_calendario:editar`): envía ya el correo de hoy, con el mismo contenido, asunto y código que el automático, a los destinatarios activos configurados en Configuración → Correo diario (pide confirmación; deshabilitado si no hay destinatarios). Queda en Logs (`MAIL-014`) y en el registro de envíos. El envío por SMTP no guarda copia en la carpeta Enviados del buzón (solo lo enviado desde el webmail).
- **Envío manual, "Todos los usuarios activos" (24/11/2026):** marca a todos en la lista y luego se puede desmarcar a quien no deba recibirlo ("todos menos uno"); "Todos" queda en estado intermedio y un contador muestra "N de M seleccionados". Se envía exactamente a los marcados. Antes, "Todos" deshabilitaba la lista y no permitía excluir a nadie.
- Con varios destinatarios, el correo sale en copia oculta: nadie ve los correos de los demás ([Correo-SMTP.md](Correo-SMTP.md#envío)).
- Si hoy no hay eventos, el automático no sale y queda `MAIL-013` en el log.
- Si el scheduler no logra iniciar, la app sigue sirviendo y el log lo dice: `[scheduler] no se pudo iniciar (…): sin correo diario ni sincronización de configuración`.
- **Un solo envío por día, aunque haya varias réplicas o reinicios** (25/11/2026): antes de enviar, la tarea registra `correo_diario` + fecha en `tbl_ejecucion` (índice único); solo la instancia que lo logra envía, las demás lo dejan en el log (`MAIL-015`).
- El scheduler vive dentro del proceso web: con más de un worker o réplica, el correo diario sale duplicado. Por eso el contenedor corre con un solo proceso.
- Un correo con todos los destinatarios en el campo `To` deja ver la lista completa de correos a cada destinatario.


## Hora del correo diario (configurable, desde el 25/11/2026)

- Setting `mailing_daily_hora` (HH:MM, 24 horas, hora de Colombia; por defecto `07:30`). Se edita en **Configuración → Correo diario** (permiso *Configuración · Correo diario*), junto al interruptor, el asunto y los destinatarios (botón *Guardar correo diario*).
- Al guardar, la tarea programada se **reprograma de inmediato** (`scheduler.reprogramar_diario`, sin reiniciar); en otras réplicas, en el siguiente ciclo de sincronización (máx. 30 s). Queda `MAIL-019` en Logs.
- Días: lunes a viernes. Sigue saliendo una sola vez por día aunque cambie la hora (si ya salió hoy, no se repite: `MAIL-015`).
- El Panel muestra la hora y el próximo envío según este valor.

## Dónde se configura (desde el 25/11/2026)

| Pantalla | Qué hay |
|---|---|
| **Configuración → Correo diario** | Interruptor activo/pausado, hora de envío, asunto y destinatarios (con "Todos" y confirmación). Permiso propio en la matriz: *Configuración · Correo diario* (el Administrador base lo tiene completo). Rutas: `POST /admin/configuracion/correo-diario` y `/admin/configuracion/correo-diario/interruptor` |
| **Configuración → Correo (SMTP)** | Con qué cuenta salen los correos (servidor, cuenta, remitente) |
| **Calendario y mailing** | Lo operativo: hitos, envío manual (exportar un rango), resumen del correo diario (estado, hora, destinatarios) con el botón **Enviar correo diario** y el enlace *Configurar correo diario →* |
