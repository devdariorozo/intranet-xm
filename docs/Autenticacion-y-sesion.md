# Autenticación y sesión

Ingreso con correo y contraseña, sesión del lado del servidor (cookie de sesión del navegador con un identificador) y control de acceso por rol.

## Rutas

| Método | Ruta | Acceso | Qué hace |
|---|---|---|---|
| GET | `/login` | Público | Formulario de ingreso |
| POST | `/login` | Público | Valida credenciales; si son correctas, crea la sesión y redirige a `/` (303). Si no, vuelve al formulario con "Correo o contraseña incorrectos." Si la cuenta está bloqueada por intentos fallidos: "Demasiados intentos fallidos. Intenta de nuevo en N minutos." |
| GET | `/logout` | Público | Cierra la sesión **en el servidor** (esa cookie no vuelve a servir) y redirige a `/login` |
| POST | `/sesion/pulso` | Con sesión | Señal de una pestaña abierta (`static/js/sesion.js`, cada 60 s). No cuenta como actividad. 401 + `{"login": ...}` si la sesión ya terminó |
| POST | `/sesion/cerrando` | Con sesión | Aviso de que una pestaña se cerró o salió de la página (`navigator.sendBeacon`). 204 |
| POST | `/theme` | Con sesión | Guarda el tema del usuario (`system`, `light`, `dark`) |
| GET | `/health` | Público | `{"status": "ok", "app": ...}` para el healthcheck de Docker/Kubernetes |

## Flujo

1. `authenticate()` (`app/auth.py`) busca el usuario por correo en minúsculas, exige `is_active` y verifica el hash bcrypt (máximo 72 bytes).
2. Si es válido, actualiza `last_login`, pone en 0 el contador de intentos fallidos y abre una sesión en `tbl_sesion` (`app/sesiones.py`): la cookie guarda `user_id` y un identificador aleatorio nuevo; la tabla, su huella SHA-256.
3. Cada ruta protegida usa una dependencia:
   - `require_user`: sin sesión, sesión cerrada o vencida (ver [Cierre de sesión](#cierre-de-sesión-04122026)) o usuario inactivo → 401 → el manejador redirige a `/login` (con `?motivo=` si acaba de vencer, para mostrar el aviso).
   - `permiso(modulo, accion)`: exige ese permiso del rol en la matriz de [Roles y permisos](Roles-y-permisos.md) (Panel, Logs y cada vista del menú); si no → 403 y queda en el log (`AUTH-003`).
   - `require_superadmin`: exige el rol 1 (`superadmin`); solo en `POST /admin/usuarios/restaurar`, `/admin/calendario/restaurar` y `/admin/kb/restaurar` (herramienta interna de ver y restaurar lo eliminado). Si no → 403 y queda en el log (`AUTH-003`). Las cards de Configuración se rigen por su permiso en la matriz.
   - En las rutas de usuarios, además, `exigir_administrable` aplica la [jerarquía por id](#roles-jerarquía-por-id).

## Roles (jerarquía por id)

El **rango de un rol es su id** en `tbl_rol` (`rol_id`): **1 es el de mayor rango**. No hay un campo "nivel": un rol nuevo toma el siguiente id y queda por debajo de todos los existentes. La regla vive en un solo lugar (`app/auth.py`: `puede_administrar`, `puede_asignar_rol`, `roles_asignables`, `exigir_administrable`, `es_ultimo_superadmin`) y todo se administra **desde el sistema** (Roles y permisos, Usuarios), no a mano en la base.

| Id (`users.rol_id`) | Rol | Quién | Acceso |
|---|---|---|---|
| 1 | `superadmin` · Superadministrador | Equipo de Montechelo (desarrollo y puesta en marcha) | Todos los permisos, siempre; lo único exclusivo es ver y restaurar lo eliminado |
| 2 | `admin` · Administrador | Administradores del cliente | Según su matriz de permisos |
| 3 | `colaborador` · Colaborador | Usuarios del cliente | Según su matriz; por defecto: Inicio, Calendario, Asistente, Notificaciones y Perfil |
| 4+ | Roles creados | Según el cliente | Según su matriz |

Reglas (desde el 25/11/2026):

1. **Quien tiene el rol N ve, crea, edita y asigna usuarios con roles N o mayores** (N, N+1…), nunca menores. Ejemplos: el rol 3 crea usuarios 3, 4, 5…, nunca 1 ni 2; el Administrador (2) crea Administradores y Colaboradores, nunca Superadministradores; un **Superadministrador (1) puede crear otros Superadministradores desde la pantalla**.
2. **Sin escalamiento:** los selectores de rol (crear, importar CSV/XLSX, cambiar rol) solo muestran los roles permitidos, y el servidor responde 403 si se fuerza otro.
3. **Roles:** se crean desde Roles y permisos (nombre y permisos en un solo paso; el id lo asigna la base). Se editan los permisos de los roles posteriores al propio, **nunca el propio** ni el Superadministrador (1). Nadie da un permiso que no tiene.
4. **Sobre sí mismo:** nadie se desactiva, se elimina ni cambia su acceso a IA, y su contraseña la cambia en Perfil. Su rol solo lo puede **bajar** (a un id mayor), nunca subir (`ROL-004` en el log).
5. **Siempre queda un Superadministrador activo:** no se puede desactivar, eliminar ni bajar de rol al último.
6. **Listados:** Usuarios muestra solo a quienes el actor puede administrar (su rol y los de menor rango), más su propia fila. Un Administrador no ve a los Superadministradores.
7. Cada intento negado responde **403** y queda en Control → Logs (`AUTH-003`).

**Rol operativo** (Facilitador / Gestor / Ambos): se asigna solo desde Administración → Usuarios; en Perfil se ve en solo lectura.

**Puesta en marcha:** la cuenta Superadministrador es `superadmin@groupcosbpo.com` (**Desarrollo Montechelo**), la misma en local, QA y PRO ([Usuario inicial](#usuario-inicial)). Después, todo se gestiona desde el sistema. Lo que cada rol ve y hace se configura en [Roles y permisos](Roles-y-permisos.md). No aplica el multi-cliente: cada instalación es de un solo cliente, con su propia base.

## Bloqueo por intentos fallidos (26/11/2026)

- Por **cuenta**, no por IP (detrás del balanceador todos llegan con la misma IP).
- Tras `login_intentos_max` fallos **seguidos** (por defecto 5) la cuenta queda bloqueada `login_bloqueo_minutos` (por defecto 5). Mientras dure, no entra ni con la contraseña correcta.
- Un ingreso correcto pone el contador en 0; al vencer el bloqueo, la cuenta vuelve a tener todos sus intentos.
- Se guarda en `users.login_fallidos` y `users.login_bloqueado_hasta`: sobrevive a reinicios y despliegues.
- Parámetros en **Configuración → Aplicación** (bloque "Bloqueo de inicio de sesión"), sin reiniciar. Rangos: 3–20 intentos y 1–1.440 minutos. No se puede desactivar.
- Al bloquear: log `AUTH-008` y alerta en la campana para quienes ven el Panel. En **Usuarios** la cuenta muestra "Bloqueada hasta HH:MM" y el botón **Desbloquear** (permiso editar usuarios; log `AUTH-009`). Asignar una contraseña nueva también la desbloquea.
- Límite conocido: un correo que no existe nunca muestra el mensaje de bloqueo.

## Sesión

### Protección CSRF (25/11/2026)

`app/csrf.py`: cada sesión tiene un token secreto; toda petición que cambia datos (POST, PUT, PATCH, DELETE) debe traerlo en la cabecera `X-CSRF-Token` o en el campo `csrf_token`, o responde **403** ("La página expiró…") y queda en el log (`AUTH-006`). También se rechaza si `Origin`/`Referer` es de otro sitio. El token lo agregan solos `static/js/app.js` (a todos los formularios POST y a `fetch`) y el formulario de inicio de sesión. El middleware lee el cuerpo una vez y se lo entrega intacto a la ruta.

`RuntimeSessionMiddleware` (`app/main.py`) extiende el `SessionMiddleware` de Starlette:

| Aspecto | Valor |
|---|---|
| Firma | `itsdangerous` con la `secret_key` de la tabla `settings` (se genera sola en el primer arranque) |
| Duración | Cookie de sesión del navegador (sin `Max-Age`): se borra al cerrar el navegador. La vigencia real la controla el servidor (`tbl_sesion`) |
| Cookie | `session`, `httponly`, `samesite=lax` |
| `secure` | Solo si `app_env` no es `development`/`dev`/`local`: en QA/PRO la app debe ir detrás de HTTPS |

### Cierre de sesión (04/12/2026)

Hallazgo del cliente (03/12): al cerrar la pestaña o el navegador, o al apagar el equipo, la sesión seguía abierta al volver. **Causa:** la sesión vivía solo en una cookie firmada con `Max-Age` de 14 días, que el navegador conservaba aunque se cerrara, y "Cerrar sesión" solo la borraba de ese navegador (una copia seguía sirviendo). No era caché del navegador.

Ahora (`app/sesiones.py`, tabla `tbl_sesion`, `static/js/sesion.js`):

| Caso | Qué pasa |
|---|---|
| Cerrar sesión | Se marca cerrada en el servidor (`AUTH-010`): esa cookie no vuelve a servir, aunque alguien la haya copiado |
| Sin acciones del usuario | A los `sesion_inactividad_minutos` (por defecto 30) se cierra (`AUTH-011`): "Tu sesión se cerró por inactividad" |
| Cerrar la pestaña (si era la última), el navegador o apagar/suspender el equipo | Con `sesion_cerrar_con_navegador = true`: cada pestaña abierta envía un pulso cada 60 s; al cerrarse avisa con `sendBeacon`. Si en 15 s no llega otra señal (recarga, otra página u otra pestaña abierta) o pasan 3 min sin pulsos, se cierra (`AUTH-012`). Además la cookie, al ser de sesión, desaparece al cerrar el navegador |
| Varias pestañas abiertas | Cerrar una no cierra la sesión: las demás responden al aviso (`BroadcastChannel`) |
| Desactivar, eliminar o restablecer la contraseña de un usuario | Se cierran todas sus sesiones abiertas (`AUTH-013`) |

- El pulso **no** cuenta como actividad: una pestaña abierta sin uso igual vence por inactividad.
- Las páginas con sesión se envían con `Cache-Control: no-store`: "Atrás" después de salir no muestra datos guardados.
- Configuración → Aplicación, bloque "Cierre de sesión": minutos de inactividad (5–720) y la casilla de cierre al cerrar la intranet o el navegador.
- Las sesiones cerradas se borran a los 30 días (tarea programada 03:15).
- Al desplegar esta versión, las sesiones anteriores dejan de servir: todos ingresan una vez de nuevo.
- En celulares, si el navegador queda en segundo plano más de 3 minutos, puede pedir ingresar de nuevo (el sistema operativo detiene las pestañas).

## Política de contraseñas

Desde el 24/11/2026: mínimo **8 caracteres** con al menos **una mayúscula**, **una minúscula**, **un número** y **un carácter especial** (el espacio no cuenta). Ejemplo válido: `Ejemplo#2026`. Máximo 72 bytes (límite de bcrypt).

- **Una sola fuente:** `PASSWORD_RULES` en `app/auth.py`. La usan el servidor (`validate_password()`, que dice exactamente qué falta) y la pantalla (`app/static/js/password.js`), así que nunca divergen.
- **Control visual compacto:** en Perfil, en Usuarios (crear) y en el diálogo de asignar contraseña, cada campo muestra una **barra de progreso** de 5 tramos (rojo, ámbar, verde) y una sola línea con lo que falta, o "✓ Contraseña válida"; botón Mostrar/Ocultar y, en Perfil, si la confirmación coincide. El botón de guardar se habilita solo cuando la contraseña cumple.
- **El servidor manda:** aplica la misma regla al crear usuarios, al restablecer, al importar CSV/XLSX (las filas que no cumplen se omiten y se cuentan) y al cambiar la contraseña en el perfil.
- Las contraseñas existentes no se invalidan: la regla aplica al crear o cambiar una.

## Usuario inicial

El acceso vive **solo en la tabla `users`** (correo, rol y contraseña con hash bcrypt). La app no crea administradores ni lee contraseñas del `.env`; si al arrancar no hay ningún administrador activo, lo avisa en el log.

**Única cuenta inicial: Superadministrador** `superadmin@groupcosbpo.com` ("Desarrollo Montechelo", rol id 1), con los **mismos datos en local, QA y PRO**. La contraseña inicial es la misma en los tres ambientes y **se solicita al coordinador de desarrollo**; en el repositorio solo está su hash bcrypt. Tras el primer ingreso se cambia en Perfil. Los demás usuarios se crean desde la app.

| Ambiente | Cómo se crea |
|---|---|
| Todos (local, QA y PRO) | Seed `seeds/20261126_insert_datos_iniciales.sql` (la crea con su hash bcrypt al instalar la base) |

Si se olvida la contraseña o la cuenta no entra: [crear o recuperar un administrador por base de datos](#crear-o-recuperar-un-administrador-por-base-de-datos).

Cambiar una contraseña: Perfil → Contraseña (la propia) o Admin → Usuarios → Restablecer (la de otro usuario).

### Crear o recuperar un administrador por base de datos

Solo si nadie con rol admin o superadmin puede ingresar. La contraseña nunca se escribe en el SQL: se guarda su hash bcrypt.

1. Generar el hash (pide la contraseña sin mostrarla ni dejarla en el historial; debe cumplir la política):
   ```bash
   uv run --no-project -- python -c "import getpass; from app.auth import hash_password, validate_password; p = getpass.getpass('Contraseña: '); e = validate_password(p); print(e or hash_password(p))"
   ```
2. Base de Datos ejecuta en la base del ambiente (con el hash del paso 1):
   ```sql
   -- Recuperar el acceso de un admin existente
   UPDATE users SET password_hash = 'HASH_BCRYPT_AQUI', is_active = 1, rol_id = 2
   WHERE email = 'correo.admin@dominio.com';

   -- O crear uno nuevo (rol_id = 1 Superadministrador, 2 Administrador, 3 Colaborador)
   INSERT INTO users (email, full_name, password_hash, rol_id, operative_role, theme, avatar_path, is_active, ai_access, created_at)
   VALUES ('correo.admin@dominio.com', 'Administrador', 'HASH_BCRYPT_AQUI', 2, 'ambos', 'system', '', 1, 1, NOW());
   ```
3. La contraseña se entrega por un canal seguro, nunca en el repositorio ni en el correo de la solicitud.

## Observaciones

- No hay límite de peticiones en `/login` (sí bloqueo por intentos fallidos por cuenta).
- Cambiar la `secret_key` en `settings` invalida todas las sesiones abiertas.
- `/docs` y `/openapi.json` (Swagger de FastAPI) quedan expuestos sin sesión porque no se desactivaron.
