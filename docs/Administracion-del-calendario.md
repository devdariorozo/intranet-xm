# Administración del calendario

Creación, edición y borrado de eventos, y carga de eventos con IA a partir de texto libre. Según el permiso `admin_calendario` en [Roles y permisos](Roles-y-permisos.md) (`/admin/calendario`): ver, crear (también con IA), editar (y mailing) y eliminar.

## Rutas

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/admin/calendario` | Lista de eventos (`admin_calendario:ver`), últimos 10 correos de `mail_log`, usuarios activos (para elegir destinatarios) y estado del mailing diario |
| POST | `/admin/calendario/crear` | Crea un evento: fecha, hora (opcional), categoría, título, descripción (`crear`) |
| POST | `/admin/calendario/{id}/editar` | Edita un evento (`editar`) |
| POST | `/admin/calendario/{id}/borrar` | Borrado lógico de un evento (`eliminar`) |
| POST | `/admin/calendario/borrar-todo` | Borrado lógico de **todos** los eventos del calendario (`eliminar`) |
| POST | `/admin/calendario/ia` | Carga con IA en dos pasos (ver abajo; `crear`) |

Los envíos de correo (`/admin/calendario/mailing`, `/preview`, `/mailing-diario/probar`) están en [Mailing-del-calendario.md](Mailing-del-calendario.md).

## Pantalla (estándar del sistema, 25/11/2026)

- **Hito** = evento o punto de control del calendario (término del cliente). Formulario "Nuevo hito / punto de control" con obligatorios marcados (*).
- **Hitos programados**: del más reciente al más antiguo (por fecha del hito), en solo lectura. **Editar** (ícono ✎) abre un diálogo con los campos; **Eliminar** (🗑) pide confirmación. **Eliminar todos** también.
- **Borrado lógico** (`calendar_events.deleted_at`): un hito eliminado sale del calendario, de Inicio, del Panel y de los correos; solo el **Superadministrador** ve **Eliminados** y restaura en lote (`POST /admin/calendario/restaurar`). Log: `CAL-001`, `CAL-002`.
- **Mailing → "¿Cómo se ve el calendario en el correo?"** (antes "Formato"): *Cuadrícula del mes* (mes completo de la fecha "Desde" en el cuerpo), *Lista de hitos del rango* (entre "Desde" y "Hasta" en el cuerpo) o *Archivo PDF adjunto* (el sistema genera el PDF y lo adjunta solo). La pantalla explica cada opción al elegirla. Los archivos propios se agregan en **Anexos**, en la ventana "Enviar mailing".

## Hora del evento

`_parse_time()` acepta `HH:MM`, `H:MM`, `HH:MM:SS`, 12 h con a. m./p. m., `14h30`, `14 hrs`, "a las 14:00". Si no se entiende, queda sin hora.

## Carga de eventos con IA

`ai.parse_calendar_events()` (`app/services/ai.py`). Requiere proveedor de IA configurado. Mismos bloqueos que el asistente: si el usuario no tiene acceso a IA o ya alcanzó su tope mensual de tokens, no se llama al proveedor y se pide cargar los hitos manualmente (queda `IA-005` en Logs y una alerta en la campana de quienes ven el Panel).

1. **Paso 1 · prompt:** el usuario escribe en lenguaje natural (ej. "el 20 tenemos capacitación a las 2 p. m."). La IA devuelve un JSON `{"events":[{event_date, event_time, category, title, description}]}`:
   - Modo JSON del proveedor (`response_format: json_object`) y `temperature=0`; si el proveedor no lo soporta, reintenta sin él.
   - Fechas relativas se resuelven contra la fecha de hoy; sin hora → `08:00`; categoría dudosa → `recordatorio`.
   - Si la respuesta no es JSON válido, hace un reintento pidiendo corregirlo; si vuelve a fallar, muestra el error con un fragmento de la respuesta.
   - Se muestra una **vista previa** de los eventos detectados.
2. **Paso 2 · confirmar:** se envía `parsed_json` y se crean los eventos (descarta los que no tienen fecha válida o título).

Consumo registrado en `ai_usage` con `feature = calendar_ia` (`max_tokens` 8000).

## Observaciones

- "Borrar todo" pide confirmación en pantalla y es borrado lógico (los hitos quedan con `deleted_at`).
- Al cargar con IA, `parsed_json` viaja por el navegador: el servidor confía en lo que vuelve en el paso 2 (solo valida fecha, título y categoría).
