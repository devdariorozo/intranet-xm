# Usuarios y perfil

Administración de usuarios (según el permiso `admin_usuarios` en [Roles y permisos](Roles-y-permisos.md)) y perfil propio de cada usuario.

## Roles

| Campo | Valores | Para qué |
|---|---|---|
| `rol_id` | Id del rol (`tbl_rol.rol_id`, llave foránea): 1 Superadministrador, 2 Administrador, 3 Colaborador, 4+ creados | Lo que ve y hace lo define la matriz de [Roles y permisos](Roles-y-permisos.md) de ese rol; Inicio y Perfil los tienen todos |
| `operative_role` | `facilitador`, `gestor`, `ambos` | Informativo (rol en la operación del cliente); no restringe accesos |
| `ai_access` | sí / no | Permite o bloquea el uso del asistente de IA para ese usuario |
| `is_active` | sí / no | Inactivo no puede ingresar ni recibe correos del calendario |

## Administración (`/admin/usuarios`)

Quién puede gestionar a quién lo decide la [jerarquía por id](Autenticacion-y-sesion.md#roles-jerarquía-por-id) y la matriz de [Roles y permisos](Roles-y-permisos.md) (`admin_usuarios`: ver, crear, editar, eliminar).

**Pantalla (24/11/2026):**

| Columna | Qué muestra y qué hace |
|---|---|
| Usuario | Nombre y correo (la propia fila lleva "Tú") |
| Rol / Rol operativo | Selectores; el rol solo ofrece roles con id igual o mayor al del propio rol (un Superadministrador puede asignar Superadministrador). El rol operativo se asigna solo aquí |
| **Acceso** | Interruptor Activo/Inactivo. Apagado = la persona no puede ingresar (conserva sus datos y deja de recibir el correo diario). Desactivar pide confirmación |
| **Asistente IA** | Interruptor Permitido/Bloqueado: permite o bloquea solo el asistente |
| **Acciones** | ✏️ **Correo:** cambia el correo con el que ingresa la persona (permiso Usuarios · editar), con validación de formato y de que no esté en uso. 🔑 **Contraseña:** abre un diálogo para asignar una nueva, con barra de progreso de la política, "Generar segura" (14 caracteres, aleatoriedad criptográfica) y "Copiar"; se comparte por un canal seguro y la persona la cambia en su Perfil. 🗑 **Eliminar:** borrado lógico, con confirmación. 🔓 **Desbloquear:** solo si la cuenta está bloqueada por intentos fallidos (muestra "Bloqueada hasta HH:MM" bajo el correo); asignar contraseña también la desbloquea |

**Eliminados (solo Superadministrador):** para los demás roles, eliminar es transparente (la persona sale de la lista y su confirmación no menciona restaurar). Solo el Superadministrador ve la pestaña **Eliminados (N)** y restaura en lote: "Todos los eliminados" marca la lista, se desmarca a quien no, y **Restaurar seleccionados** (con confirmación). Restaurados quedan inactivos, a propósito. Cada acción muestra un mensaje con el nombre de la persona y queda en Admin → Logs (`USR-001` a `USR-004`).

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/admin/usuarios` · `?eliminados=1` | Usuarios activos e inactivos · usuarios eliminados (esta vista solo para el Superadministrador) |
| POST | `/admin/usuarios/crear` | Crea un usuario. Obligatorios (marcados con *): correo, nombre completo, contraseña y rol. Si hay un error (correo repetido o de un eliminado, contraseña que no cumple, campo vacío), la página vuelve con lo escrito y el error junto al campo; la contraseña se vuelve a escribir por seguridad |
| POST | `/admin/usuarios/importar` | Carga masiva desde CSV o XLSX (`email, full_name, role, operative_role, password`). Cada fila se valida por separado y se **rechaza** si: el correo no es válido, ya existe (también si es de un eliminado) o se repite en el archivo; falta el nombre; el rol o el rol operativo no existen; el rol no lo puede asignar quien importa; o la contraseña no cumple la política. No asigna roles por defecto. Log `USR-006` |
| GET | `/admin/usuarios/importar/rechazados/{token}` | Excel con las filas rechazadas de la última carga (`fila, email, full_name, role, operative_role, observacion`, **sin contraseñas**). Solo para quien hizo la carga y por 30 minutos; se guarda en memoria del proceso, no en la base |
| POST | `/admin/usuarios/{id}/correo` | Cambia el correo con el que ingresa un usuario (permiso **Usuarios · editar**, solo usuarios que el actor puede administrar; no la propia cuenta). Valida formato y que no lo use otro usuario, incluidos eliminados. Log `USR-007` |
| POST | `/admin/usuarios/{id}/reset` | Asigna una contraseña nueva (no sobre la propia cuenta: esa se cambia en Perfil) |
| POST | `/admin/usuarios/{id}/rol` | Cambia rol y rol operativo |
| POST | `/admin/usuarios/{id}/toggle` | Activa / desactiva el acceso (no sobre la propia cuenta) |
| POST | `/admin/usuarios/{id}/ia-toggle` | Permite / bloquea el asistente de IA |
| POST | `/admin/usuarios/{id}/borrar` | **Borrado lógico:** marca `deleted_at` y desactiva. **No borra nada:** conserva historial del asistente, consumo de IA (en el tablero aparece como "(eliminado)"), notificaciones y autoría. No ingresa ni aparece en listas. |
| POST | `/admin/usuarios/restaurar` | Restaura en lote los marcados (`ids`); solo Superadministrador. Quedan inactivos hasta activarlos |

**Confirmación en todo el sistema:** toda acción destructiva (eliminar usuario, documento, pregunta sugerida, evento, todos los eventos, rol; quitar la llave de IA o la foto; reindexar todo) abre un diálogo que explica el efecto y pide confirmar, con el foco inicial en Cancelar. Se declara con `data-confirm` en el formulario o botón (`app/static/js/app.js`). Tienen borrado lógico (`deleted_at`) los usuarios, los documentos de la base de conocimiento y los hitos del calendario (también "Eliminar todos"); los demás borrados (pregunta sugerida, rol, llave de IA, foto) son definitivos y así lo dice su confirmación.

### Importación CSV / XLSX

**Validación previa (25/11/2026):** si el archivo no cumple, **no se importa nada** y se dice el motivo (`USR-005` en el log): solo `.csv` (UTF-8) o `.xlsx` reales (se revisa el contenido, no solo la extensión), de hasta `usuarios_import_max_kb` (por defecto **1024 KB**) y `usuarios_import_max_filas` (por defecto **2.000 filas**), configurables en Configuración → Límites de uso, con las 5 columnas en el encabezado (`email`, `full_name`, `role`, `operative_role`, `password`; se aceptan `correo`, `nombre`, `rol`, `rol_operativo`, `contrasena`) y al menos una fila con datos. El servidor nunca lee más del límite.


`app/services/user_import.py`. Columnas (encabezado en minúsculas): `email`, `full_name`, `role`, `operative_role`, `password`.

- `role` acepta el nombre del rol tal como se ve en Roles y permisos ("Colaborador", "Administrador" o uno creado) o su id, y se guarda como `rol_id`; `operative_role` acepta los nombres del cliente ("Facilitador Metodológico", etc.). Ambos se normalizan.
- Se omiten los correos que ya existen y las contraseñas que no cumplen la política.
- Resultado: "N usuario(s) importado(s), M omitido(s), K con contraseña inválida".
- Al arrancar, si existe `data/usuarios_xmisa.csv`, se importa automáticamente (no se versiona porque trae contraseñas).

## Perfil (`/perfil`)

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/perfil` | Datos del usuario |
| POST | `/perfil` | Actualiza el nombre (el rol operativo se ve en solo lectura; lo asigna quien administra usuarios) |
| POST | `/perfil/avatar` | Sube foto (png, jpg, jpeg, webp, gif, svg; máximo 5 MB) o la elimina. Se guarda en `data/uploads/` |
| POST | `/perfil/password` | Cambia la contraseña: exige la actual, la nueva cumple la política (barra de progreso en vivo) y la confirmación coincide |

## Observaciones

- El importador trae contraseñas en texto plano dentro del archivo: el CSV/XLSX debe borrarse después de importar. El Excel de rechazados no incluye contraseñas: al corregirlo, se vuelven a escribir.
- Se aceptan avatares SVG, que pueden contener scripts si se abren directamente desde `/uploads/`.
- Si la foto de perfil no carga (por ejemplo, una copia de base sin el archivo en `data/uploads/`), se muestran las iniciales.
