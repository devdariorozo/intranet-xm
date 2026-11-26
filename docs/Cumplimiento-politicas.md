# Cumplimiento de políticas de desarrollo

Estado de la intranet XM ISA frente a las políticas de Montechelo (`desarrollador-montechelo/politicas-desarrollo`): *Políticas DevOps v1.0*, *Reglas y Normas*, *Política de gestión dinámica de configuración en backends* (13/10/2026) y *Estandarización de bases de datos*.

Corte: 23/11/2026, tarea DevTeam 1837. ✅ cumple · 🟡 parcial · ❌ no cumple (heredado) · ➖ no aplica o lo gestiona otra área.

## Configuración y secretos

| Política | Estado | Detalle |
|---|---|---|
| Configuración funcional en base de datos, no en código (DevOps Base 01-02; Dinámica §2-3) | ✅ | Tabla `settings` como única fuente: nace de `seeds/20261126_insert_datos_iniciales.sql`; el código no tiene valores por defecto, solo el catálogo de claves y tipos, y no arranca si falta una (falla explícita). El `.env` solo tiene la conexión a la base; usuarios y administradores viven solo en `users` |
| Actualización en caliente ≤ 60 s, sin reiniciar (Dinámica §3-4) | 🟡 | Snapshot en memoria + verificación cada 30 s ([Configuracion-general.md](Configuracion-general.md#caché-y-actualización-en-caliente)). Falta Redis Pub/Sub (mecanismo por defecto); el respaldo periódico solo requiere aprobación de Arquitectura |
| Reinicio solo como excepción documentada (Dinámica §8) | 🟡 | Única excepción: pool de conexiones, documentada; pendiente de aprobación |
| Observabilidad de la versión de configuración (Dinámica §6) | ✅ | `/health` expone versión, fecha de carga y errores de sincronización |
| Secretos cifrados, solo escritura desde el front, nunca en texto plano (DevOps Base 01 y 05; Dinámica §5) | ❌ | `smtp_password`, `ai_api_key` y `secret_key` están en texto plano en `settings` (`superadmin_password`, antes `admin_password`, heredada, ya no se usa). Requiere cifrado AES-256-GCM con llave maestra fuera de la base. La app ya no genera ni imprime contraseñas en el log |
| Auditoría de cambios de configuración: valor anterior y nuevo, versión, autor (Dinámica §7) | ✅ | Desde el 25/11/2026: `tbl_auditoria_config` con valor anterior y nuevo, autor, fecha y origen (pantalla, base de datos o sistema); secretos ocultos. Ver [Configuracion-general.md](Configuracion-general.md#auditoría-de-cambios-25112026) |

## Base de datos

| Política | Estado | Detalle |
|---|---|---|
| Pool ≤ 20 conexiones y límite definido (DevOps Desarrollo 10; BD 04) | ✅ | 5 + 10 por defecto, configurable en `settings` (`db_pool_*`); la app nunca pasa de 20 |
| Conexión tomada solo el tiempo de la consulta | ✅ | Ver [Configuracion-general.md](Configuracion-general.md#uso-de-conexiones) |
| Creación y modificación automática de la base al primer inicio (DevOps Base 03) | ✅ | Migraciones versionadas (`migraciones/` + `tbl_migration`) que la app aplica al arrancar en desarrollo; en QA/PRO las aplica Base de Datos con el paquete `--bundle` (el usuario de la app no tiene `ALTER`). Luego `create_all` + seeds |
| Nombres de migraciones `{YYYYMMDD}_{accion}_{objeto}` (Estandarización) | ✅ | Todas en `migraciones/`. La tabla nueva `tbl_migration` sigue el estándar (`tbl_`, columnas `mig_`) |
| Nomenclatura `db_` / `tbl_` / columnas con acrónimo (BD 02; Estandarización) | ❌ | Esquema heredado (`settings`, `users`, `key`…); bases `calendario_ia` y `calendario_ia_qa`. Las columnas nuevas siguen la convención de su tabla para no mezclar estilos. Migrarlo requiere plan con Base de Datos |
| PK autonumérica en cada tabla (BD 01) | 🟡 | Todas tienen `id` autonumérico salvo `settings` (PK = `key`) |
| Consultas con límite de 100 registros (DevOps Desarrollo 05) | ❌ | Ninguna consulta usa `LIMIT`; la búsqueda del asistente carga todos los fragmentos de la base de conocimiento |
| Usuario de base propio por app (BD 03) | ✅ | Base de Datos lo gestiona por ambiente |
| Sin `LOCK TABLE` (BD 05) | ✅ | No se usa |

## Desarrollo e implementación

| Política | Estado | Detalle |
|---|---|---|
| Docker + `docker-compose.yml` de desarrollo (DevOps Desarrollo 01, 03) | ✅ | `Dockerfile`, `docker-compose.yml` |
| Zona horaria (DevOps Desarrollo 02) | 🟡 | La app guarda la hora de Colombia y el scheduler usa `America/Bogota`; el contenedor no define `TZ` |
| Ramas `master` y `quality` (DevOps Base 04) | ✅ | |
| Documentación en `/docs` (DevOps Desarrollo 06) | ✅ | Un documento por funcionalidad |
| `README_Soporte.md` (DevOps Implementación 04) | ❌ | No existe |
| Prefix `/campaña/endpoint` en vez de subdominio (DevOps Desarrollo 04) | ❌ | Publicada por subdominio (`intranet-xm.mysoul.software`); lo define Cloud |
| Integración con RBAC corporativo (DevOps Desarrollo 08) | 🟡 | Login propio. Desde el 24/11/2026, RBAC propio con jerarquía de roles por id y matriz de permisos por módulo ([Roles-y-permisos.md](Roles-y-permisos.md)); falta integrarlo con el RBAC corporativo |
| SonarQube (DevOps Desarrollo 07) | ➖ | Por ejecutar antes del PR |
| Logs en Grafana, despliegue automático en quality | ✅ | Gestionado por Cloud |

## Un envío a la vez (envíos dobles)

Estándar de todo el sistema desde el 25/11/2026 (antes, pulsar *Enviar* varias veces en el mailing con adjuntos enviaba el mismo correo una vez por clic: se registraron 11 envíos iguales en 18 s).

| Capa | Qué hace | Dónde |
|---|---|---|
| Pantalla | Al enviar cualquier formulario POST (después de su confirmación) se desactivan sus botones y el pulsado muestra "Enviando…" hasta que la página responde; otro clic no hace nada. Excepciones: formularios que el JS maneja por su cuenta (chat), los que abren otra pestaña y los filtros/descargas (GET) | `static/js/app.js` |
| Servidor | Si el mismo usuario repite la misma acción (ruta) mientras la anterior sigue en proceso, se rechaza: formulario → vuelve a la página con el aviso; fetch → 409. Queda `AUTH-007` en Logs | `app/antidoble.py` |
| Mailing | El mismo envío (usuario, asunto, formato, fechas, destinatarios y anexos) no se repite antes de `mailing_repetir_segundos` (por defecto 60 s; 0 = sin bloqueo; Configuración → Límites de uso) aunque se pulse otra vez. Queda `MAIL-016` | `routers/admin.py` (`MAILING_REPETIR_S`) |

## Cabeceras de seguridad HTTP

Toda respuesta de la app (páginas, redirecciones 3xx, errores 4xx/5xx y archivos estáticos) sale con estas cabeceras, desde `app/cabeceras.py` (middleware más externo):

| Cabecera | Valor | Para qué |
|---|---|---|
| `Strict-Transport-Security` | `max-age=31536000` | El navegador solo entra por HTTPS durante 1 año (sin `includeSubDomains`). Por HTTP se ignora: en local no afecta. |
| `X-Content-Type-Options` | `nosniff` | El navegador no adivina el tipo de los archivos. |
| `X-Frame-Options` / `Content-Security-Policy` | `DENY` / `frame-ancestors 'none'` | Ningún sitio puede incrustar la intranet en un iframe (clickjacking). |
| `Referrer-Policy` | `strict-origin-when-cross-origin` | No se filtra la URL completa a otros sitios. |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=()` | La app no usa cámara, micrófono ni ubicación. |

Si una ruta fija su propia versión de alguna, se respeta la suya. La prueba `test_cabeceras_de_seguridad_en_toda_respuesta` lo verifica.

## Documentación de la API solo en Local

`/docs`, `/redoc` y `/openapi.json` (documentación automática de FastAPI) responden solo con `app_env` de desarrollo (Local). En QA y PRO devuelven 404: sin login mostrarían el listado completo de rutas. Prueba: `test_docs_api_solo_en_local`.

## Cabecera `Server` (despliegue)

Uvicorn responde `Server: uvicorn` (dice qué servidor se usa). No se quita desde el código sin cambiar el `Dockerfile`; en el despliegue se oculta con la variable de entorno `UVICORN_SERVER_HEADER=false` (probado con la versión de la imagen: la cabecera deja de enviarse). La gestiona Cloud.
