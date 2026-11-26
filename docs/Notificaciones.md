# Notificaciones

Avisos dentro de la intranet (campana) por usuario.

## Rutas (permiso `notificaciones:ver`)

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/notificaciones` | Últimas 30 notificaciones del usuario |
| POST | `/notificaciones/leer-todo` | Marca todas como leídas |
| POST | `/notificaciones/{id}/leer` | Marca una como leída y redirige a su enlace (o a `/notificaciones`) |

## Servicio (`app/services/notifications.py`)

| Función | Uso |
|---|---|
| `notify(session, user_id, title, body, link)` | Crea una notificación para un usuario |
| `notify_all(...)` | Crea una notificación para todos los usuarios (hoy no se usa) |
| `unread_count(session, user_id)` | Contador de la campana |
| `list_for(session, user_id, limit=30)` | Lista para la página |

## Quién genera notificaciones

| Origen | Cuándo |
|---|---|
| Mailing manual del calendario | Solo si el envío es de **un día**: "Puntos de Control de día (dd-mm)" con los títulos de los eventos, enlace a `/calendario` |
| Alertas del sistema | Ver [abajo](#alertas-del-sistema-25112026) |

## Observaciones

- El mailing diario automático no genera notificaciones in-app.
- No hay limpieza de notificaciones antiguas.


## Alertas del sistema (25/11/2026)

`app/services/alertas.py`: el sistema avisa en la campana a los usuarios activos cuyo rol tiene el permiso del **Panel** (`admin_panel:ver`; el Superadministrador siempre). Cada alerta trae un botón **Ver** que lleva a la pantalla donde se resuelve y se deduplica (el mismo aviso no se repite en unas horas).

| Alerta | Cuándo |
|---|---|
| Falló un envío de correo | Cualquier envío con estado `error` (manual o diario) |
| El correo diario no se envió: SMTP sin configurar | El envío automático (a la hora configurada en `mailing_daily_hora`) quedó en mockup; enlace a `/admin/configuracion` |
| Correo diario encendido sin destinatarios | A la hora configurada, si está encendido y no tiene a quién enviar; enlace a `/admin/configuracion#correo-diario` |
| {usuario} superó la alerta de gasto de IA | Al cruzar la alerta mensual en COP (una vez al mes por usuario) |
| {usuario} llegó a su tope mensual de tokens | Al cruzar el tope mensual por usuario (una vez al mes por usuario) |
| IA sin saldo o sin cuota / Llave de IA no válida / Proveedor de IA no responde | Cuando el proveedor rechaza una petición del chat, la carga de eventos o la búsqueda (una vez cada 6 h por tipo) |
| “{documento}” quedó sin búsqueda completa | Al subirlo o reindexarlo sin respuesta de la IA |
| Error en la intranet | Error no controlado (con su referencia para buscar en Logs) o tareas programadas sin iniciar |
