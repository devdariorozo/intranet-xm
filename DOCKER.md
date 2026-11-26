# Despliegue con Docker (producción)

La aplicación queda dockerizada con **un solo servicio**:

| Servicio | Imagen | Rol |
|----------|--------|-----|
| `app`    | build local (`Dockerfile`) | Intranet FastAPI (Calendario + Asistente IA) en el puerto **8000** |

La **base de datos es externa** (MySQL directo, no dockerizado). La app se conecta a
ella mediante la variable `DATABASE_URL` (o las variables `DB_*`).

Al arrancar, la app **crea las tablas** y **siembra el usuario admin** automáticamente
sobre esa BD externa. El healthcheck usa el endpoint `/health`.

---

## 1. Requisitos
- Docker Engine + Docker Compose v2 (`docker compose`, sin guion).
- Un **MySQL disponible en red** (en el host o en un servidor remoto) al que el
  contenedor pueda conectarse.

## 2. Configurar el entorno
Copia la plantilla y edita los valores (este archivo **no** se sube al repo):

```bash
cp .env.example .env
```

Como mínimo define en `.env`:

- `DATABASE_URL` (o `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`) — conexión a la BD **externa**. Es lo único que la app lee del entorno: la configuración está en la tabla `settings` y los usuarios, incluido el administrador, en la tabla `users`. Según dónde corra el MySQL:
  - **MySQL en el mismo host** (Docker Desktop): usa `host.docker.internal`.
    ```
    mysql+pymysql://usuario:password@host.docker.internal:3306/calendario_ia?charset=utf8mb4
    ```
  - **MySQL remoto / Azure**: usa su IP o dominio:
    ```
    mysql+pymysql://usuario:password@MI_HOST:3306/calendario_ia?charset=utf8mb4
    ```
- SMTP e IA (opcionales) si se quieren correos y asistente activos.

> **Tip:** si la contraseña de la BD tiene caracteres `# @ : /`, codifícalos en la URL:
> `#`→`%23`, `@`→`%40`, `:`→`%3A`, `/`→`%2F`.

## 3. Levantar
```bash
docker compose up -d --build
```

Cuando el contenedor esté `healthy`, la intranet queda en:

```
http://localhost:8000
```

## 4. Operación
```bash
docker compose ps                 # estado y salud del contenedor
docker compose logs -f app        # logs de la aplicación
docker compose down               # detener (los datos de app persisten en el volumen)
docker compose down -v            # detener y BORRAR el volumen de appdata (¡cuidado!)
```

Los uploads y los logs diarios (`data/logs/intranet-xm-AAAA-MM-DD.log`) persisten en el volumen `appdata`. En QA/PRO, Cloud debe montar `/app/data` como volumen persistente ([docs/Registro-de-eventos.md](docs/Registro-de-eventos.md)).

---

## Notas de producción

- **HTTPS:** con `APP_ENV=production` las cookies de sesión son *secure*, por lo que
  la app debe ir **detrás de un proxy/redirección HTTPS** (Nginx, Traefik, Azure App
  Gateway, etc.). Para una prueba rápida por HTTP plano, pon `APP_ENV=development`.
- **Un solo worker:** el planificador de avisos (APScheduler) vive en el proceso de la
  app; por eso corre con un único worker para no duplicar envíos. Para escalar a varias
  réplicas, mover el scheduler a un servicio aparte.
- **Puerto:** se publica `8000:8000`. Cambia el lado izquierdo para exponer otro puerto
  del host (p. ej. `80:8000` detrás del proxy).
- **Backups:** respaldar el MySQL externo con `mysqldump` o tu estrategia habitual de
  la base de datos.

## Desarrollo local con Docker (`docker-compose-local.yml`)

Archivo propio para trabajar en el equipo del desarrollador. **No lo usa Cloud** (el de despliegue es `docker-compose.yml`, que no se toca) y no cambia el `Dockerfile`: construye la misma imagen con la etiqueta `intranet-xm:local`.

| Aspecto | Cómo queda |
|---|---|
| Base de datos | Tu MySQL local del `.env` (`DB_HOST=127.0.0.1`, base `dbd_calendario_ai`). El contenedor usa la red del equipo (`network_mode: host`) porque MySQL escucha solo en `127.0.0.1` |
| URL | `http://localhost:9000` (igual que sin Docker). No correr a la vez el `uvicorn` local |
| Código | `app/`, `migraciones/`, `seeds/` y `data/` se montan desde la carpeta del repo: los cambios se ven al guardar (`--reload`) y los logs quedan en `data/logs/` |
| Usuario | El contenedor escribe con tu usuario (`UID`/`GID`, por defecto 1000) |
| Migraciones | En `development` la app las aplica sola al arrancar |

```bash
docker compose -f docker-compose-local.yml up --build -d   # primera vez o si cambia requirements.txt
docker compose -f docker-compose-local.yml up -d           # el día a día
docker compose -f docker-compose-local.yml logs -f app     # ver la salida
docker compose -f docker-compose-local.yml down            # apagar
```

Requisito: Docker en Linux (en Docker Desktop de Windows/Mac `network_mode: host` no aplica igual; ahí usar el `uvicorn` local).
