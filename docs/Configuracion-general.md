# Configuración general

Casi toda la configuración vive en la tabla `settings` (clave/valor) y se administra desde la interfaz. El `.env` solo lleva la conexión a la base de datos.

## Dónde vive cada cosa

| Configuración | Dónde | Cómo se cambia |
|---|---|---|
| Conexión a la base de datos | `.env` (`DB_*` o `DATABASE_URL`) | Editar `.env` y reiniciar |
| Usuarios y administradores (correo, rol, contraseña con hash bcrypt) | Tabla `users` | Admin → Usuarios, Perfil. Sin ningún admin: [por base de datos](Autenticacion-y-sesion.md#crear-o-recuperar-un-administrador-por-base-de-datos) |
| Todo lo demás (incluida la contraseña SMTP) | Tabla `settings` | Admin → Configuración, Base de conocimiento, Calendario. Cada card de Configuración se ve o se edita según su permiso en [Roles y permisos](Roles-y-permisos.md) (ver = la ve; editar = la cambia): `admin_config` (Aplicación), `admin_correo` (Correo SMTP), `admin_correo_diario` (Correo diario), `admin_adjuntos` (Archivos adjuntos), `admin_limites` (Límites de uso) y `admin_ia_config` (Inteligencia artificial) |

> El `.env` no lleva contraseñas de la aplicación: ni del admin ni del SMTP. La app no crea administradores al arrancar; si no hay ninguno activo, lo avisa en el log.

## Claves de `settings`

**Un solo punto de verdad:** la tabla `settings`. Las claves, su valor inicial y su descripción se crean con el seed [`seeds/20261126_insert_datos_iniciales.sql`](../seeds/20261126_insert_datos_iniciales.sql) (`INSERT IGNORE`: nunca pisa un valor existente). El código **no tiene valores por defecto**: `app/appsettings.py` solo tiene el **catálogo** (`CATALOG`: qué claves necesita la app y qué tipo/rango es válido).

- Al arrancar, `appsettings.load()` valida el catálogo completo. Si falta una clave o un valor es inválido, la app **no arranca** y lista qué corregir (normalmente: aplicar migraciones).
- Al guardar desde Admin, cada valor se valida antes de escribirlo (400 si es inválido).
- Valores iniciales de una instalación nueva: `app_env=development`, correo diario apagado, SMTP y llave de IA vacíos, tope de 200.000 tokens; prompt, preguntas rápidas y demás valores afinados en QA.
- Clave nueva: migración nueva con su `INSERT IGNORE` (valor + `detail`) y su entrada en `CATALOG`.

Cada fila tiene la columna `detail` con la explicación de la clave en lenguaje claro (qué hace, valores posibles y efecto). Consulta rápida:

```sql
SELECT `key`, detail FROM settings ORDER BY `key`;
```

| Clave | Valor inicial (migración) | Pantalla |
|---|---|---|
| `app_name` | `PULSE XM ISA` | Configuración |
| `app_env` | `development` | Configuración → Aplicación → **Entorno**: Local (`development`), Calidad (`qa`) o Producción (`production`). Calidad y Producción funcionan igual: cookie de sesión `secure` (solo HTTPS) y sin modelo local de embeddings. En ningún entorno se muestra al usuario el detalle técnico de un error de IA (queda en Logs). Local permite HTTP y aplica migraciones al arrancar |
| `base_url` | `http://localhost:9000` | Configuración. Se guarda, pero ninguna parte del código la usa |
| `login_intentos_max` | `5` | Configuración → Aplicación → **Intentos fallidos permitidos** (3–20, seguidos, por cuenta). Al superarlos la cuenta se bloquea ([Autenticación](Autenticacion-y-sesion.md#bloqueo-por-intentos-fallidos-26112026)) |
| `login_bloqueo_minutos` | `5` | Configuración → Aplicación → **Minutos de bloqueo** (1–1.440). Se desbloquea sola al vencer o desde Usuarios → Desbloquear |
| `smtp_*` | Ver [Correo-SMTP.md](Correo-SMTP.md) | Configuración |
| `mailing_subject` · `mailing_daily_hora` | `Prueba Intranet XM ISA` · `07:30` | Configuración → **Correo diario** |
| `asistente_adjunto_tipos` · `asistente_adjunto_max_mb` | `.pdf,.docx,.doc,.txt,.md` · `10` | Configuración → **Archivos adjuntos** (solo tipos que la app sabe leer) |
| `mailing_adjuntos_tipos` · `mailing_adjuntos_max_archivos` · `mailing_adjuntos_max_mb` · `mailing_adjuntos_total_mb` | Office, PDF, JPG/PNG, TXT/CSV · `5` · `10` · `15` | Configuración → **Archivos adjuntos** (total máximo 25 MB) |
| `kb_archivo_tipos` · `kb_archivo_max_mb` | `.pdf,.docx,.doc,.txt,.md` · `20` | Configuración → **Archivos adjuntos** |
| `asistente_max_caracteres` · `riesgo_min_palabras` · `riesgo_max_caracteres` | `4000` · `3` · `1500` | Configuración → **Límites de uso** |
| `usuarios_import_max_kb` · `usuarios_import_max_filas` | `1024` · `2000` | Configuración → **Límites de uso** |
| `mailing_repetir_segundos` | `60` | Configuración → **Límites de uso** (0 = sin bloqueo) |
| `smtp_security` · `smtp_from_name` · `smtp_reply_to` | según proveedor · nombre de la app · vacío | Configuración → **Correo (SMTP)**. Ver [Correo-SMTP.md](Correo-SMTP.md) |
| `mailing_daily_enabled` | `false` | Configuración → **Correo diario** (interruptor) |
| `mailing_daily_recipients` | vacío (no se envía a nadie) | Configuración → **Correo diario** (destinatarios). Ids de `users` separados por coma |
| `log_retention_days` | `30` | Solo base de datos. Días que se conservan los archivos de log diarios ([Registro-de-eventos.md](Registro-de-eventos.md)) |
| `db_pool_size` · `db_max_overflow` · `db_pool_timeout` · `db_pool_recycle` · `db_pool_pre_ping` | `5` · `10` · `30` · `3600` · `true` | Solo base de datos (no hay pantalla). Aplican al reiniciar; tope total 20. Ver [excepción](#excepción-documentada-pool-de-conexiones-db_pool_) |
| `ai_*` | Ver [Proveedor-de-IA-y-consumo.md](Proveedor-de-IA-y-consumo.md) | Configuración → Inteligencia artificial (incluye el tope mensual de tokens por usuario) |
| `secret_key` | Vacía; la app genera una aleatoria (64 hex) al arrancar | No se edita desde la interfaz |
| `chat_system_prompt` | Prompt base | Base de conocimiento |

## Rutas

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/admin/configuracion` | Formulario con la configuración actual y la lista de proveedores SMTP. Entra quien tenga `ver` en al menos una de las cards; solo ve las cards de sus permisos |
| POST | `/admin/configuracion` | Card **Aplicación** (botón *Guardar aplicación*): entorno, nombre y URL base; permiso `admin_config:editar`. Recarga el caché |
| POST | `/admin/configuracion/adjuntos` | Card **Archivos adjuntos** (tipos y límites del asistente, mailing y base de conocimiento); permiso `admin_adjuntos:editar` |
| POST | `/admin/configuracion/limites` | Card **Límites de uso**; permiso `admin_limites:editar` |
| POST | `/admin/configuracion/correo/probar` | Prueba la conexión SMTP guardada sin enviar correos; permiso `admin_correo:editar` |
| POST | `/admin/configuracion/correo-diario` · `/admin/configuracion/correo-diario/interruptor` | Card **Correo diario**: hora, asunto, destinatarios e interruptor; permiso `admin_correo_diario:editar` |
| POST | `/admin/configuracion/correo` | Card **Correo (SMTP)** (botón *Guardar correo*); permiso `admin_correo:editar`. La card **Inteligencia artificial** guarda en `/admin/configuracion/ia` |
| POST | `/admin/configuracion/ia` · `/admin/configuracion/ia/quitar-llave` | Card Inteligencia artificial: proveedor, llave, modelos, costos y límites; permiso `admin_ia_config:editar`. Ver [Proveedor-de-IA-y-consumo.md](Proveedor-de-IA-y-consumo.md) |

## Card Inteligencia artificial: cambio de proveedor

Al elegir un proveedor de la lista se completan su URL (solo lectura) y sus modelos; **Personalizado** deja URL y modelos vacíos para escribirlos. Al cambiar de proveedor también se vacían **precio por 1M de tokens, tasa de cambio y alerta de gasto** y se piden de nuevo (dependen del proveedor y el modelo). Si ya había una llave guardada y se cambia de proveedor, se **exige** la llave nueva (también en el servidor), para no dejar la llave de un proveedor apuntando a otro.

## Auditoría de cambios (25/11/2026)

`app/auditoria.py` y tabla `tbl_auditoria_config`: cada cambio de una clave queda con **valor anterior, valor nuevo, quién, cuándo y origen**:
- **pantalla**: desde Administración (todo pasa por `_set_setting`);
- **base de datos**: cambio con SQL directo, detectado por la sincronización en caliente (cada 30 s);
- **sistema**: la app (ej. la `secret_key` del primer arranque).

Las contraseñas y llaves (`smtp_password`, `ai_api_key`, `secret_key`, `superadmin_password`) **nunca se guardan**: se registra "•••• (valor oculto)" o "(vacío)". Se consulta en **Configuración → Historial de cambios** (del más reciente al más antiguo). Lo ve todo el que pueda entrar a Configuración (`ver` en al menos una card); es solo lectura y muestra los cambios de todas las claves.

## Caché y actualización en caliente

Sigue la *Política de gestión dinámica de configuración en backends* (Montechelo, 13/10/2026):

- **Lectura:** `appsettings.get()` lee siempre de un snapshot en memoria; las lecturas ordinarias no consultan la base.
- **Snapshot atómico:** `appsettings.load()` arma la configuración completa y la reemplaza de una sola vez (nunca se mezclan valores viejos y nuevos).
- **Sincronización:** cada **30 s** (`SETTINGS_SYNC_SECONDS` en `app/services/scheduler.py`; la política exige máximo 60 s) un job compara la huella del contenido de `settings` con la vigente y, si cambió, recarga en caliente. Aplica a cambios desde el panel, desde otra instancia o con SQL directo: **no hay que reiniciar**. Si la base no responde, conserva la última configuración válida y suma un error.
- **Al recargar:** se recrea el cliente de IA (por si cambió la llave o el proveedor) y se actualiza el nombre de la app en las plantillas.
- **Observabilidad:** `/health` expone `settings_version` (huella), `settings_loaded_at`, `settings_sync_errors` y la configuración del pool.
- **Usuarios:** `users` no pasa por esta caché; un cambio de contraseña (hash bcrypt) aplica en el siguiente inicio de sesión.

### Excepción documentada: pool de conexiones (`db_pool_*`)

| Campo | Valor |
|---|---|
| Parámetros | `db_pool_size`, `db_max_overflow`, `db_pool_timeout`, `db_pool_recycle`, `db_pool_pre_ping` |
| Razón técnica | El pool de SQLAlchemy se crea con el motor al arrancar y no admite cambiar su tamaño en caliente; recrearlo con peticiones en curso cortaría transacciones abiertas |
| Recurso que se reinicializa | El proceso de la app (pod) |
| Alternativa evaluada | Recrear el motor en caliente (`engine.dispose()` + motor nuevo): descartada porque varios módulos guardan referencia al motor y las sesiones abiertas quedarían en el pool viejo |
| Procedimiento | Cambiar el valor en `settings` y reiniciar el pod (Cloud) en ventana de bajo uso; la app lee los valores al arrancar con una conexión de un solo uso |
| Tope | Política DevOps: máximo **20** conexiones por proyecto (`db_pool_size + db_max_overflow`); si se supera, la app ajusta `db_max_overflow` y lo deja en el log |
| Aprobación | Pendiente de Arquitectura / Jefatura de Desarrollo |

## Uso de conexiones

Regla del proyecto (`app/database.py`): **tomar conexión → consultar → soltarla → trabajo lento con los datos ya en memoria → tomar otra solo para guardar**. Nunca se retiene una conexión mientras se espera a SMTP, a la IA o a la lectura de archivos.

- `get_session()` / `new_session()`: sesiones con `expire_on_commit=False` (los objetos siguen usables después de soltar la conexión, sin volver a consultar).
- `release(session)`: confirma y devuelve la conexión al pool ya. Se usa antes de: enviar correo (`mailer.send_email`, mailing manual), llamar a la IA (`answer`, `answer_stream`, `parse_calendar_events`) y calcular embeddings (`_embed`, también en la indexación de documentos).
- El registro en `mail_log` y el consumo de IA se guardan con una conexión corta al final.

## Observaciones

- Secretos (API key de IA, contraseña SMTP, `secret_key`) en texto plano en `settings`.
- `superadmin_password` (antes `admin_password`, heredada) sigue en `settings` de QA/PRO **en texto plano**; la app no la usa (el acceso vive solo en `users`). Pendiente de cifrar o vaciar con Base de Datos.
- (Corregido 23/11/2026) `DOCKER.md` mencionaba `APP_DATABASE_URL`, `SECRET_KEY` y `ADMIN_EMAIL` como variables del `.env`, pero el código no las lee.
