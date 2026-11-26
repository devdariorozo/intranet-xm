# PULSE · Intranet XM ISA (Calendario inteligente + Asistente IA)

Versión reducida de la intranet PULSE de Grupo COS para XM ISA. Tiene **dos funciones**, por solicitud del cliente: el **calendario inteligente** de compromisos de la operación, con envío por correo, y el **asistente virtual con IA**, que responde sobre la base de conocimiento de la VMO. No incluye Lecciones aprendidas, Proceso de gestión ni Comunicación del equipo.

Documentación detallada por funcionalidad: [`docs/`](docs/README.md).

## ¿Para qué es?

- **Colaborador:** ver los compromisos del día y del mes (L–V, con festivos de Colombia), consultar al asistente sobre el modelo de ejecución, matrícula, adherencia y riesgos, adjuntar un Word o PDF para resumirlo o redactar un acta, mejorar la redacción de un riesgo y descargar respuestas en PDF.
- **Administrador:** gestionar usuarios (individual o por CSV/XLSX), crear eventos a mano o con IA desde texto libre, enviar el calendario por correo, encender o pausar el correo diario, cargar y reindexar documentos de la base de conocimiento, configurar el proveedor de IA, el SMTP y los topes, y revisar el consumo de tokens y su costo en USD/COP. Recibe en la campana de **Notificaciones** las alertas del sistema (correo fallido o sin destinatarios, IA sin saldo o tope alcanzado, errores) con enlace a dónde resolverlas.
- **Automático:** correo diario (asunto configurable; por defecto "Prueba Intranet XM ISA") de lunes a viernes, a la hora configurable en Configuración → Correo diario (por defecto 07:30), con los eventos de hoy.

## Tecnologías

| Capa | Tecnología |
|---|---|
| Backend | Python 3.12 (imagen `python:3.12-slim`), FastAPI, Uvicorn, SQLModel / SQLAlchemy, pydantic-settings |
| Vistas | Jinja2 (HTML renderizado en servidor), JavaScript y CSS propios (`app/static`); favicon = la mascota del menú (`app/static/img/favicon.svg`) |
| Sesión y seguridad | Cookie firmada con itsdangerous, contraseñas con bcrypt, CSRF, bloqueo por intentos fallidos y cabeceras de seguridad (HSTS, nosniff, anti-iframe) |
| Base de datos | MySQL 8 (`PyMySQL`) en QA/PRO; PostgreSQL (`psycopg`) soportado; SQLite como respaldo local |
| IA | SDK `openai` contra OpenAI o Gemini (los proveedores probados de punta a punta). Modelo de chat `gpt-4o-mini`, embeddings `text-embedding-3-small` |
| Embeddings locales | `sentence-transformers` + `torch` CPU (`paraphrase-multilingual-MiniLM-L12-v2`), cuando el proveedor no está disponible |
| Documentos | pypdf, PyMuPDF, python-docx (lectura), reportlab (PDF), openpyxl (XLSX) |
| Tareas programadas | APScheduler dentro del proceso web |
| Correo | SMTP con autodetección de proveedor (Titan para la cuenta de notificaciones XM ISA) |
| Infraestructura | Docker; en QA/PRO, Kubernetes (EKS) gestionado por Cloud |

## Arquitectura

```
Navegador ──► app (FastAPI, un solo proceso) ──┬─► MySQL (usuarios, eventos, KB, settings, consumo, mail_log)
                                              ├─► Proveedor de IA (chat, carga de eventos, embeddings)
                                              ├─► Modelo de embeddings local (torch, fallback)
                                              └─► SMTP (mailing manual y diario a la hora configurada)
```

```
intranet-xm/
├── app/
│   ├── main.py           Arranque: tablas, settings, seeds, scheduler, sesión y rutas
│   ├── config.py         Conexión a la base desde el .env
│   ├── appsettings.py    Configuración en la tabla settings (valores por defecto y caché)
│   ├── database.py       Motor SQLAlchemy y create_all
│   ├── models.py         Tablas (SQLModel)
│   ├── seed.py           Datos iniciales (admin, eventos, KB, prompt, sugerencias)
│   ├── auth.py           Login, sesión, roles y política de contraseñas
│   ├── routers/          auth_routes, pages (inicio, calendario, asistente), account (perfil, notificaciones), admin
│   ├── services/         ai, documents, calendar_export, mailer, smtp_providers, scheduler, notifications, user_import, uploads, holidays_co
│   ├── templates/        Vistas Jinja2 (admin/ y partials/)
│   └── static/           css, img, js
├── tests/                Pruebas pytest (SQLite temporal)
├── docs/                 Documentación por funcionalidad
├── migraciones/          Todo el SQL del esquema, versionado ({YYYYMMDD}_{accion}_{objeto}.sql)
├── data/                 SQLite local y uploads (no se versiona)
├── Dockerfile · docker-compose.yml (Cloud) · docker-compose-local.yml (desarrollo) · DOCKER.md
├── az-pipeline-prd.yaml  Pipeline de PRO (en la rama quality: az-pipeline-qa.yaml)
└── .env.example
```

### Puertos por ambiente

| Servicio | Desarrollo (tradicional) | Desarrollo (Docker) | QA / PRO |
|---|---|---|---|
| App | 9000 (`--port 9000`) | 9000 con `docker-compose-local.yml` (8000 con el de Cloud) | Kubernetes, lo gestiona Cloud |
| MySQL | 3306 (MySQL local) | El MySQL local en `127.0.0.1` (red del equipo) | Clúster gestionado por Base de Datos |

## Levantamiento

Requisitos: [uv](https://docs.astral.sh/uv/) (recomendado; instala Python 3.12 si no está) o Python 3.12, MySQL 8 local (o SQLite sin instalar nada) y, para Docker, Docker con Compose v2.

```bash
cp .env.example .env   # completar la conexión (ver docs/Base-de-datos.md); contraseñas entre comillas simples
```

Único archivo de entorno: `.env` en la raíz (no se versiona). La contraseña (`DB_PASSWORD`) va **entre comillas simples** (`'...'`): así se leen literal, con `# $ ! * @ : /` o espacios, tanto en la app como con `source` y con Docker Compose. Dentro de las comillas no puede ir otra comilla simple. De ahí la app **solo lee la conexión a la base**; toda la configuración (incluida la contraseña SMTP) está en la tabla `settings`, nace de las migraciones y se administra desde la interfaz ([docs/Configuracion-general.md](docs/Configuracion-general.md)). El código no tiene valores por defecto: si falta una clave, la app no arranca y dice cuál.

### Usuarios y administradores: solo en la base de datos

El acceso vive **únicamente en la tabla `users`** (contraseñas con hash bcrypt). La app no crea administradores ni lee contraseñas del `.env`.

- **Única cuenta inicial, la misma en local, QA y PRO:** Superadministrador `superadmin@groupcosbpo.com` ("Desarrollo Montechelo", rol id 1). La crea el seed `seeds/20261126_insert_datos_iniciales.sql` (en el repositorio solo va su hash bcrypt). La contraseña inicial se solicita al coordinador de desarrollo; tras el primer ingreso se cambia en Perfil. Si se olvida o no entra: [recuperarla por base de datos](docs/Autenticacion-y-sesion.md#crear-o-recuperar-un-administrador-por-base-de-datos).
- **Los demás usuarios se crean desde la app** (Admin → Usuarios: crear o importar). Para cambiar una contraseña: Perfil → Contraseña, o Admin → Usuarios → Contraseña (otro admin).
- Si no hay ningún administrador activo, la app lo avisa en el log al arrancar.

### Con uv (recomendado)

Más rápido que `pip` (instala desde caché en segundos) y carga el `.env` completo, contraseñas entre comillas simples incluidas, sin `source`.

```bash
uv venv --python 3.12                                   # crea .venv (no se versiona)
uv pip install --index-strategy unsafe-best-match -r requirements.txt   # versiones exactas; torch CPU: descarga pesada solo la primera vez
uv run --no-project --env-file .env -- python -m app.migrate           # estructura (migraciones/) + datos base (seeds/)
uv run --no-project --env-file .env -- uvicorn app.main:app --port 9000 --reload
```

- `--no-project`: el repo no tiene `pyproject.toml`; uv usa el `.venv` de la raíz.
- `--env-file .env`: pasa al proceso las variables del `.env` (la conexión a la base), contraseñas entre comillas simples incluidas.
- Con la base creada (vacía), esos comandos dejan la app funcionando: tablas, roles y permisos, configuración, prompt, preguntas rápidas, la cuenta Superadministrador y 6 eventos `[DEMO]` del calendario. En local la app además lo aplica sola al arrancar.

### Tradicional (pip)

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt       # instala torch CPU: descarga pesada la primera vez
set -a && source .env && set +a                 # exporta la conexión (contraseña entre comillas simples)
.venv/bin/python -m app.migrate
.venv/bin/uvicorn app.main:app --port 9000 --reload
```

Al arrancar crea las tablas, siembra los datos iniciales e inicia el scheduler. El proceso ocupa ~880 MB de RAM porque carga el modelo de embeddings local.

### Docker

**Para desarrollar en local usa `docker-compose-local.yml`** (archivo propio, no lo usa Cloud): la app en `http://localhost:9000` con tu MySQL local del `.env`, el código montado y recarga al guardar:

```bash
docker compose -f docker-compose-local.yml up --build -d   # primera vez
docker compose -f docker-compose-local.yml up -d           # el día a día
```

Detalle en [DOCKER.md](DOCKER.md#desarrollo-local-con-docker-docker-compose-localyml). `docker-compose.yml` es el de despliegue (Cloud): levanta solo la app en el puerto 8000 y se conecta al MySQL del host por `host.docker.internal`.

```bash
docker compose up -d --build     # crear imagen y levantar
docker compose logs -f app       # ver logs
docker compose ps                # estado y healthcheck (/health)
docker compose down              # bajar (conserva el volumen de data/)
docker compose down -v           # bajar y BORRAR el volumen de data/
```

> - La imagen pre-descarga el modelo de embeddings (~120 MB) para no esperarlo en el primer arranque.
> - Corre con **un solo proceso**: el correo diario vive en el proceso web y con varios workers o réplicas saldría duplicado.
> - QA y PRO no usan Docker Compose: los despliega Cloud con su pipeline (`az-pipeline-qa.yaml` en `quality`, `az-pipeline-prd.yaml` en `master`). Esos archivos y el `Dockerfile` no se modifican.

### URL pública temporal del local (presentaciones)

Con la app local arriba en el 9000 (uv o Docker), [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) crea una URL `https://…trycloudflare.com` que cualquiera puede abrir, sin cuenta ni configuración:

```bash
cloudflared tunnel --url http://localhost:9000
```

La URL sale en la consola (recuadro "Your quick Tunnel has been created!"). Se cierra con `Ctrl+C`.

> - **La URL cambia en cada ejecución** y deja de funcionar al cerrar el túnel.
> - **Quien tenga el enlace llega a tu equipo:** úsala solo durante la presentación y ciérrala al terminar. Entra con los usuarios de tu base local (datos de prueba, nunca datos del cliente).
> - El inicio de sesión y la protección CSRF funcionan igual que en `localhost` (verificado). El entorno debe seguir en **Local** (Configuración → Aplicación).

## Base de datos

Base de desarrollo: `dbd_calendario_ai` en MySQL 8 local (QA: `calendario_ia_qa`, PRO: `calendario_ia`). Detalle completo, sentencias para crear base y usuario, y cómo traer una copia de QA: [docs/Base-de-datos.md](docs/Base-de-datos.md).

| Tabla | Contenido |
|---|---|
| `users` | Usuarios, roles, permiso de IA |
| `notifications` | Notificaciones in-app y alertas del sistema (campana) |
| `chat_messages` | Historial del asistente |
| `calendar_events` | Eventos del calendario |
| `kb_documents` / `kb_chunks` | Base de conocimiento y fragmentos con embeddings |
| `chat_suggestions` | Preguntas rápidas |
| `settings` | Configuración clave/valor, con la descripción de cada clave (`detail`) |
| `ai_usage` | Consumo de tokens |
| `mail_log` | Registro de correos |
| `tbl_migration` | Control de migraciones aplicadas (archivo, huella, fecha, usuario) |

### Migraciones

La **estructura** está en [`migraciones/`](migraciones/README.md) y los **datos base** en [`seeds/`](seeds/README.md); ambos se aplican en todos los ambientes. Punto inicial limpio (26/11/2026): `migraciones/20261126_create_esquema_inicial.sql` + `seeds/20261126_insert_datos_iniciales.sql` y `seeds/20261126_insert_eventos_demo.sql`. Desde ahí, un archivo `{YYYYMMDD}_{accion}_{objeto}.sql` por cambio, idempotente y en orden de nombre. Lo aplicado en cada base queda registrado en `tbl_migration` (los seeds como `seeds/<archivo>`).

| Para | Comando |
|---|---|
| Ver qué está aplicado y qué falta | `uv run --no-project --env-file .env -- python -m app.migrate --status` |
| Aplicar lo pendiente (migraciones + seeds) | `uv run --no-project --env-file .env -- python -m app.migrate` |
| Armar el paquete para el despliegue | `uv run --no-project --env-file .env -- python -m app.migrate --bundle paquete.sql` |
| Paquete sin acceso a la base destino | `… python -m app.migrate --bundle paquete.sql --desde 20261126_create_esquema_inicial.sql` |
| Aplicar a mano | `for f in migraciones/*.sql seeds/*.sql; do mysql -h HOST -u USUARIO -p BASE < "$f"; done` (o uno por uno en DBeaver) |

- **Desarrollo:** la app aplica lo pendiente sola al arrancar.
- **QA/PRO:** la app no ejecuta cambios; avisa en el log y en `/health` (`migrations_pending`). Base de Datos aplica el paquete **antes** del despliegue (orden BD → Cloud, vía Brayan). Arranque limpio: base vacía + paquete completo (sin `--desde`), que incluye migraciones y seeds y los deja registrados.
- **Cambio nuevo:** crear una migración nueva (nunca editar una ya aplicada) y actualizar el modelo en `app/models.py`. Reglas en [migraciones/README.md](migraciones/README.md#agregar-una-migración).
- **No va en SQL:** el valor de la `secret_key` (llave aleatoria); lo genera la app al arrancar si falta (`app/seed.py`). Ninguna contraseña va en texto plano: la cuenta Superadministrador va en migración/seed solo con su hash bcrypt.

### Datos base (seeds)

Los mismos en todos los ambientes, por el mismo comando; con ellos la app arranca y se ingresa a configurar lo demás:

| Dato | Fuente | Ambientes |
|---|---|---|
| Roles base y matriz de permisos | `seeds/20261126_insert_datos_iniciales.sql` | Todos |
| Configuración `settings` (valor inicial + descripción) y prompt del asistente | `seeds/20261126_insert_datos_iniciales.sql` | Todos |
| Preguntas rápidas del asistente | `seeds/20261126_insert_datos_iniciales.sql` | Todos |
| Cuenta Superadministrador (`superadmin@groupcosbpo.com`), única cuenta inicial | `seeds/20261126_insert_datos_iniciales.sql` | Todos |
| 6 eventos `[DEMO]` del calendario (2 de hoy) | `seeds/20261126_insert_eventos_demo.sql` | Todos |
| `secret_key` | `app/seed.py` al arrancar (solo si falta) | Todos |

### DBeaver

Nueva conexión → **MySQL**:

| Campo | Desarrollo |
|---|---|
| Host / Puerto | `localhost` / `3306` |
| Base de datos | `dbd_calendario_ai` |
| Usuario / Contraseña | `DB_USER` / `DB_PASSWORD` del `.env` |
| Driver properties | `allowPublicKeyRetrieval=true`, `useSSL=false` |

## Uso

| | Desarrollo | QA | PRO |
|---|---|---|---|
| **Ingreso** | http://localhost:9000/login | https://intranet-xm-qa.mysoul.software/login | https://intranet-xm.mysoul.software/login |
| **Calendario** | `/calendario` | `/calendario` | `/calendario` |
| **Asistente** | `/asistente` | `/asistente` | `/asistente` |
| **Administración** | `/admin` | `/admin` | `/admin` |
| **Salud** | `/health` | `/health` | `/health` |

Usuario inicial en todos los ambientes: `superadmin@groupcosbpo.com` (Superadministrador). Contraseña: se solicita al coordinador de desarrollo; recuperación: [docs/Autenticacion-y-sesion.md](docs/Autenticacion-y-sesion.md#crear-o-recuperar-un-administrador-por-base-de-datos).

> En local el SMTP arranca vacío: los correos quedan como "mockup" en `mail_log` y no se envía nada a usuarios reales. Para probar envíos reales con una cuenta propia (Gmail con contraseña de aplicación): [docs/Correo-SMTP.md](docs/Correo-SMTP.md#probar-envíos-reales-con-gmail).

## Pruebas

```bash
uv pip install pytest httpx
uv run --no-project -- python -m pytest -q
```

Usan una base SQLite temporal y fuerzan el modo sin IA.

Estado al 25/11/2026: 63 pruebas, todas pasan.

## Licencia

Todos los derechos reservados a Montechelo.
