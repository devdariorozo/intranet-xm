# Migraciones de base de datos

La **estructura** de la base (tablas), versionada y en orden. Junto con los **datos base** de [`../seeds/`](../seeds/README.md) sirve para instalar una base desde cero, actualizar una existente y armar el paquete que se adjunta a la solicitud de despliegue. Primero se aplican las migraciones y luego los seeds, en todos los ambientes.

- **Motor:** MySQL 8 · `utf8mb4`.
- **Nombre:** `{YYYYMMDD}_{accion}_{objeto}.sql` (estándar de bases de datos de Montechelo). Se aplican en **orden de nombre**.
- **Idempotentes:** cada archivo se puede ejecutar más de una vez sin dañar nada (`IF NOT EXISTS`, `INSERT IGNORE`, verificación previa del `ALTER`).
- **Control:** lo aplicado queda en `tbl_migration` (archivo, huella SHA-256, fecha y usuario de base de datos).

**Punto inicial (26/11/2026):** el sistema nunca estuvo en producción real, así que el historial de cambios se consolidó en un solo archivo de estructura, más los seeds de datos base, que arrancan la base **limpia**. Desde aquí, cada cambio nuevo va en su propio archivo.

| Archivo | Qué hace |
|---|---|
| `20261126_create_esquema_inicial.sql` | Esquema completo: las 16 tablas en orden de dependencia (roles y permisos, usuarios con `rol_id` y bloqueo de inicio de sesión, configuración, auditoría, ejecuciones programadas, asistente, consumo de IA, notificaciones, calendario, base de conocimiento con archivo original, bitácora de correos y `tbl_migration`). Sin datos |
| `20261204_create_tbl_sesion.sql` | Tarea 1962: `tbl_sesion`, sesiones del lado del servidor (cerrar sesión de verdad, inactividad y cierre al cerrar el navegador) |

Datos base (roles, configuración, cuenta Superadministrador, eventos de ejemplo): [`../seeds/`](../seeds/README.md).

## Automático (recomendado)

Desde la raíz del proyecto, con el `.env` apuntando a la base:

```bash
uv run --no-project --env-file .env -- python -m app.migrate --status   # qué está aplicado y qué falta
uv run --no-project --env-file .env -- python -m app.migrate            # aplica lo pendiente (migraciones + seeds) y lo registra
```

Al arrancar, la app hace lo mismo **solo en desarrollo** (`app_env = development`). En QA/PRO no ejecuta cambios: avisa en el log y en `/health` (`migrations_pending`), porque allí los aplica Base de Datos antes del despliegue y el usuario de la app no tiene permiso de `ALTER`.

> La imagen Docker de QA/PRO hoy copia solo `app/` (y `.dockerignore` excluye `*.sql`), así que allí `/health` no puede listar pendientes. No es un riesgo: si Base de Datos no aplicó el paquete, la app no arranca y el log dice qué clave falta. Para tener el aviso en `/health` habría que agregar `COPY migraciones ./migraciones` al `Dockerfile` (lo gestiona Cloud).

## Manual

Ejecutar los archivos en orden de nombre con un usuario que tenga permisos de `CREATE`, `ALTER` e `INSERT`:

```bash
for f in migraciones/*.sql; do mysql -h HOST -P 3306 -u USUARIO -p BASE < "$f"; done
```

También se pueden abrir y ejecutar uno por uno en DBeaver. Ejecutados a mano no quedan registrados en `tbl_migration`; para que queden, usar el paquete (abajo) o correr después `python -m app.migrate`, que los vuelve a pasar sin cambios y los registra.

## Paquete para despliegue (QA / PRO)

Un solo `.sql` con lo pendiente de una base y su registro en `tbl_migration`, para adjuntarlo a la solicitud de despliegue (orden: **Base de Datos aplica el paquete → Cloud despliega el código**):

```bash
# Con acceso de lectura a la base destino: incluye exactamente lo que le falta
uv run --no-project --env-file .env -- python -m app.migrate --bundle paquete_qa.sql

# Sin acceso a la base: desde una migración en adelante
uv run --no-project --env-file .env -- python -m app.migrate --bundle paquete.sql --desde 20261126_create_esquema_inicial.sql
```

**Arranque limpio en QA/PRO (26/11/2026):** Base de Datos deja la base **vacía** (sin tablas) y ejecuta el paquete completo, generado **sin** `--desde`: crea la estructura, carga los seeds (datos base) y deja todo registrado en `tbl_migration`. Después se despliega el código.

## Lo que no va en SQL

- **Valor de la `secret_key`:** el seed crea la fila vacía y la app le genera un valor aleatorio al arrancar (`app/seed.py`).
- **Usuarios y administradores:** viven solo en la tabla `users` de cada base. El seed `20261126_insert_datos_iniciales.sql` crea la única cuenta inicial (Superadministrador `superadmin@groupcosbpo.com`); los demás usuarios se crean desde la app. Crear o recuperar un admin en QA/PRO: [docs/Autenticacion-y-sesion.md](../docs/Autenticacion-y-sesion.md#crear-o-recuperar-un-administrador-por-base-de-datos).

El código no tiene valores por defecto: si falta una clave de `settings` o su valor es inválido, la app no arranca y lista qué corregir (catálogo en `app/appsettings.py`).

## Agregar una migración

1. A partir del punto inicial, cada cambio va en un archivo nuevo: `migraciones/{YYYYMMDD}_{accion}_{objeto}.sql` (acción: `create`, `add`, `modify`, `insert`, `drop`…). Si dos del mismo día dependen entre sí, asegurar el orden en el nombre (por ejemplo `20261124_1030_add_...`).
2. Hacerla idempotente y con cabecera: fecha, tarea, qué cambia y si va antes del despliegue.
3. Si cambia una tabla, actualizar también el modelo en `app/models.py`. Si agrega una clave de configuración, incluir su `INSERT IGNORE` (valor + `detail`) y registrarla en `CATALOG` (`app/appsettings.py`).
4. No editar una migración ya aplicada en QA/PRO: crear una nueva. `--status` marca como *MODIFICADA* un archivo que cambió después de aplicarse.
5. Tablas y columnas nuevas siguen el estándar de nombres (`tbl_`, acrónimo en columnas), salvo columnas nuevas en tablas heredadas, que siguen la convención de su tabla.
