# Base de datos

Modelo de datos de la intranet, cómo se crea y cómo se arma la base en local.

## Conexión

`app/config.py` (`pydantic-settings`) lee la conexión del `.env` de la raíz y `app/database.py` crea el motor SQLAlchemy.

| Prioridad | Origen | Ejemplo |
|---|---|---|
| 1 | `DATABASE_URL` completa | `mysql+pymysql://usuario:clave@host:3306/base?charset=utf8mb4` |
| 2 | Por partes: `DB_ENGINE`, `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME` | La contraseña se codifica sola (no hay que escapar `# @ : /`) |
| 3 | Nada definido (sin `DB_HOST`) | SQLite en `data/pulse.db` |

- Motores soportados: `mysql+pymysql` (QA y PRO) y `postgresql+psycopg`.
- En MySQL el motor usa `pool_pre_ping`, `pool_recycle=3600` e `isolation_level=READ COMMITTED` (los cambios de configuración se ven de inmediato).

## Migraciones (`migraciones/`)

Todo el esquema está versionado en [`migraciones/`](../migraciones/README.md): la estructura; los datos base, en [`seeds/`](../seeds/README.md). Punto inicial limpio (26/11/2026): `migraciones/20261126_create_esquema_inicial.sql` + `seeds/20261126_insert_datos_iniciales.sql` y `seeds/20261126_insert_eventos_demo.sql`; desde ahí, un archivo `{YYYYMMDD}_{accion}_{objeto}.sql` por cambio, idempotente y en orden de nombre. Lo aplicado en cada base queda en la tabla de control `tbl_migration`.

| Cómo | Comando o acción |
|---|---|
| Ver estado | `uv run --no-project --env-file .env -- python -m app.migrate --status` |
| Aplicar lo pendiente | `uv run --no-project --env-file .env -- python -m app.migrate` |
| Paquete para despliegue | `uv run --no-project --env-file .env -- python -m app.migrate --bundle paquete.sql` |
| Manual | Ejecutar los `.sql` en orden con `mysql` o DBeaver |
| Al arrancar la app | En desarrollo aplica lo pendiente; en QA/PRO solo avisa (log y `/health` → `migrations_pending`) |

- **QA/PRO:** Base de Datos aplica el paquete **antes** del despliegue (orden BD → Cloud). Si falta una columna que el modelo ya tiene, la app no arranca.
- **Respaldo:** después de las migraciones, `init_db()` ejecuta `SQLModel.metadata.create_all()`, que crea cualquier tabla del modelo que falte, pero **no modifica** tablas existentes. Todo cambio a una tabla existente va como migración nueva.
- Detalle, reglas para agregar migraciones y lo que no puede ir en SQL (admin, `secret_key`): [migraciones/README.md](../migraciones/README.md).

## Tablas

| Tabla | Modelo | Contenido |
|---|---|---|
| `users` | `User` | Usuarios: correo (único), nombre, hash bcrypt, rol (`rol_id`, llave foránea a `tbl_rol`: 1 Superadministrador, 2 Administrador, 3 Colaborador o uno creado), rol operativo (`facilitador`/`gestor`/`ambos`), tema, avatar, activo, permiso de IA, último ingreso |
| `notifications` | `Notification` | Notificaciones in-app por usuario (título, cuerpo, enlace, leída) |
| `chat_messages` | `ChatMessage` | Historial del asistente por usuario (rol `user`/`assistant`, contenido, fuentes) |
| `calendar_events` | `CalendarEvent` | Eventos: fecha, hora, categoría, título, descripción, creador |
| `kb_documents` | `KBDocument` | Documentos de la base de conocimiento (título, archivo, versión, activo) |
| `kb_chunks` | `KBChunk` | Fragmentos de cada documento (~900 caracteres), su embedding en JSON (`LONGTEXT`) y `embedding_model`, el modelo con que se calculó (la pantalla lo usa para avisar que hay que reindexar) |
| `tbl_kb_archivo` | `KBArchivo` | Archivo original de cada documento (`LONGBLOB`, uno por documento), para reindexar y descargar. Se borra en cascada con el documento |
| `chat_suggestions` | `ChatSuggestion` | Preguntas rápidas del asistente |
| `tbl_rol` | `Rol` | Roles; el id es el rango (1 = Superadministrador, mayor rango). Ver [Roles-y-permisos.md](Roles-y-permisos.md) |
| `tbl_rol_permiso` | `RolPermiso` | Permisos de cada rol por módulo y acción |
| `tbl_auditoria_config` | `AuditoriaConfig` | Historial de cambios de `settings`: clave, valor anterior y nuevo (secretos enmascarados), quién, origen (`pantalla`, `base de datos`, `sistema`) y fecha. Ver [Configuracion-general.md](Configuracion-general.md#auditoría-de-cambios-25112026) |
| `tbl_ejecucion` | `Ejecucion` | Control de tareas programadas: una fila por tarea y día (índice único `eje_tarea` + `eje_fecha`), para que el correo diario salga una sola vez aunque haya varias réplicas |
| `tbl_migration` | (sin modelo; la maneja `app/migrate.py`) | Migraciones aplicadas: archivo, checksum SHA-256, fecha y usuario de base de datos |
| (columnas) | `users.login_fallidos` · `users.login_bloqueado_hasta` | Bloqueo por intentos fallidos de inicio de sesión: fallos seguidos y hasta cuándo está bloqueada la cuenta |
| (columnas) | `users.last_seen_at` | Última actividad del usuario (se actualiza al navegar, máx. una vez por minuto); la usa el Panel |
| (columnas) | `deleted_at` | Borrado lógico en `users`, `kb_documents` y `calendar_events`: lo eliminado no se muestra ni se usa, y el Superadministrador lo restaura |
| `settings` | `Setting` | Configuración clave/valor (app, SMTP, IA, mailing, límites, `superadmin_email`, `secret_key`, prompt) y `detail`, la descripción de cada clave. Ver [Configuracion-general.md](Configuracion-general.md) |
| `ai_usage` | `AIUsage` | Consumo de tokens por usuario, función (`chat`, `risk`, `calendar_ia`) y modelo. Los embeddings no se registran |
| `mail_log` | `MailLog` | Registro de cada correo: asunto, destinatarios, estado (`sent`, `error`, `mockup`) y detalle |

Fechas: hora de Colombia (UTC-5) guardada sin zona horaria (`DATETIME`).

## Datos iniciales (seeds)

Un solo camino: `python -m app.migrate` (estructura de `migraciones/` y luego datos base de `seeds/`, iguales en todos los ambientes):

| Dato | Fuente | Ambientes |
|---|---|---|
| Roles base y matriz de permisos | `seeds/20261126_insert_datos_iniciales.sql` | Todos |
| Configuración (`settings`: valor inicial + descripción), prompt del asistente | `seeds/20261126_insert_datos_iniciales.sql` | Todos |
| Preguntas rápidas del asistente | `seeds/20261126_insert_datos_iniciales.sql` | Todos |
| Única cuenta inicial: Superadministrador (`superadmin@groupcosbpo.com`, "Desarrollo Montechelo"; contraseña inicial igual en los tres ambientes, se solicita al coordinador de desarrollo; en el repositorio solo su hash bcrypt) | `seeds/20261126_insert_datos_iniciales.sql` | Todos |
| 6 eventos `[DEMO]` del calendario (2 de hoy) | `seeds/20261126_insert_eventos_demo.sql` | Todos |
| Demás usuarios | Se crean desde la app (Admin → Usuarios) | Todos |
| `secret_key` (valor aleatorio) | `app/seed.py`, al arrancar | Todos (solo si está vacía) |
| Colaboradores reales | `data/usuarios_xmisa.csv`, si existe (no se versiona) | Opcional |

> La app no crea administradores: el acceso vive solo en `users`. Para cambiar una contraseña: Perfil → Contraseña o Admin → Usuarios → Restablecer. Sin ningún admin con acceso: [crearlo por base de datos](Autenticacion-y-sesion.md#crear-o-recuperar-un-administrador-por-base-de-datos).

## Crear la base en local (MySQL)

Copiar y pegar en una consola de MySQL con un usuario administrador (`sudo mysql` o `mysql -uroot -p`). Reemplazar `TU_PASSWORD_LOCAL_AQUI` por la misma contraseña de `DB_PASSWORD` del `.env` (en el `.env` va entre comillas simples: `DB_PASSWORD='...'`).

```sql
CREATE DATABASE IF NOT EXISTS dbd_calendario_ai
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE USER IF NOT EXISTS 'intranet_xm'@'localhost' IDENTIFIED BY 'TU_PASSWORD_LOCAL_AQUI';
CREATE USER IF NOT EXISTS 'intranet_xm'@'127.0.0.1' IDENTIFIED BY 'TU_PASSWORD_LOCAL_AQUI';

GRANT ALL PRIVILEGES ON dbd_calendario_ai.* TO 'intranet_xm'@'localhost';
GRANT ALL PRIVILEGES ON dbd_calendario_ai.* TO 'intranet_xm'@'127.0.0.1';
FLUSH PRIVILEGES;
```

Luego, desde la raíz del proyecto:

```bash
uv run --no-project --env-file .env -- python -m app.migrate                        # crea las tablas (migraciones) y carga los datos base (seeds)
uv run --no-project --env-file .env -- uvicorn app.main:app --port 9000 --reload
```

Validar:

```bash
mysql -uintranet_xm -p -h127.0.0.1 dbd_calendario_ai -e "SHOW TABLES; SELECT email, rol_id FROM users;"
```

Recrear desde cero (**borra todos los datos locales**):

```sql
DROP DATABASE IF EXISTS dbd_calendario_ai;
CREATE DATABASE dbd_calendario_ai CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

## Copia de QA en local

Para reproducir casos con datos reales se puede importar un volcado de QA (`calendario_ia_qa`, solo lectura con `--single-transaction --no-tablespaces`). Después de importarlo, aplicar las migraciones (`python -m app.migrate`) y, **antes de arrancar la app sobre la copia**:

```sql
UPDATE settings SET value = 'false' WHERE `key` = 'mailing_daily_enabled';
UPDATE settings SET value = ''      WHERE `key` IN ('smtp_user', 'smtp_from', 'smtp_password', 'ai_api_key');
UPDATE settings SET value = 'development' WHERE `key` = 'app_env';
-- Correos de usuarios reemplazados por ficticios (deja solo el admin para iniciar sesión)
UPDATE users SET email = CONCAT('usuario', LPAD(id, 2, '0'), '@ejemplo.local') WHERE email <> 'superadmin@groupcosbpo.com';
```

Sin esto, el correo diario (a la hora de `mailing_daily_hora`) escribe a los usuarios reales del cliente y el asistente consume la API key del cliente. La copia contiene datos personales: solo en el MySQL local, nunca en un repositorio.

## Ambientes

| Ambiente | Base | Host |
|---|---|---|
| Local | `dbd_calendario_ai` | `127.0.0.1:3306` |
| QA | `calendario_ia_qa` | Clúster Aurora MySQL de Montechelo (lo gestiona Base de Datos) |
| PRO | `calendario_ia` | Mismo clúster que QA |

## Observaciones

- Casi no hay claves foráneas con borrado en cascada (salvo `tbl_kb_archivo` → `kb_documents`): por eso usuarios, documentos e hitos se eliminan con **borrado lógico** (`deleted_at`) y conservan su historial y referencias.
- `kb_chunks.embedding` puede mezclar vectores de distinta dimensión (OpenAI 1536 · modelo local 384) si se indexó con proveedores distintos. Ver [Base-de-conocimiento.md](Base-de-conocimiento.md).
