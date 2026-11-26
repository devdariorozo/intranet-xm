# Calendario inteligente

Vista de los compromisos de la operación XM ISA, de lunes a viernes, con categorías por color y festivos de Colombia. La administración de eventos está en [Administracion-del-calendario.md](Administracion-del-calendario.md) y los correos en [Mailing-del-calendario.md](Mailing-del-calendario.md).

## Rutas (cualquier usuario con sesión)

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/` | Inicio: eventos de **hoy** y de los **próximos 7 días** |
| GET | `/calendario?year=&month=` | Vista mensual en semanas de 5 columnas (L–V); sábados y domingos se omiten. Navegación mes anterior / siguiente |
| GET | `/calendario/html?year=&month=` | El mismo mes en HTML a pantalla completa (se abre en otra pestaña), generado con `render_html_month` |

## Categorías

| Clave | Etiqueta |
|---|---|
| `diaria` | Periodicidad diaria |
| `semanal` | Periodicidad semanal |
| `mensual` | Periodicidad mensual |
| `cierre` | Cierre de costos |
| `recordatorio` | Recordatorio por correo |
| `matricula` | Matrícula y adherencia |

Definidas en `EventCategory` (`app/models.py`) y `CATEGORY_LABELS` (`app/templating.py`).

## Festivos

`app/services/holidays_co.py` usa la librería `holidays` (`holidays.Colombia`) con caché por año; si la librería no está disponible, usa un conjunto mínimo. Cada día de la vista muestra el nombre del festivo si aplica.

## Observaciones

- Los eventos que caen en sábado o domingo existen en la base pero **no se ven** en la vista mensual.
- `/` y `/calendario` usan `date.today()` del servidor; el resto de la app usa hora de Colombia (`models.now()`). Si el pod corre en UTC, entre las 7 p. m. y medianoche "hoy" ya es el día siguiente.
