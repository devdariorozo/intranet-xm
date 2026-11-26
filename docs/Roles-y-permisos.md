# Roles y permisos

Qué puede ver y hacer cada usuario se configura desde **Admin → Roles y permisos** (`/admin/roles`), con una matriz por rol, módulo y acción. Lo que se ve en pantalla sale del menú real de la intranet. Código: `app/permisos.py` (catálogo y motor) y `app/auth.py` (dependencias y jerarquía).

## Modelo

| Pieza | Dónde | Qué es |
|---|---|---|
| Rol | `tbl_rol` (`rol_id`, `rol_nombre`, `rol_creado`) | Id y nombre. **El id es el rango** (1 = Superadministrador, el mayor); un rol nuevo toma el siguiente id. Los roles base son los ids 1, 2 y 3 (creados con id fijo): no se eliminan ni se les cambia el nombre |
| Permiso | `tbl_rol_permiso` | Rol + módulo + acción (`ver`, `crear`, `editar`, `eliminar`) |
| Rol del usuario | `users.rol_id` | **Id del rol**, llave foránea `fk_users_rol` a `tbl_rol.rol_id`. Renombrar un rol no afecta a sus usuarios ni a sus permisos: todo trabaja con el id |
| Módulos | `MODULOS` y `GRUPOS` en `app/permisos.py` | El menú literal, en tres secciones (ver abajo) |

## Menú: tres secciones

El menú lateral, los accesos de Inicio y la matriz de permisos usan las mismas secciones y el mismo orden. Dentro de cada sección, lo que se necesita antes va primero.

| Sección | Vistas, en orden | Por qué ese orden |
|---|---|---|
| **Administración** | Configuración → Roles y permisos → Usuarios → Base de conocimiento → Calendario y mailing | Sin configuración (SMTP, app) no sale correo; sin roles no se crean usuarios; sin documentos el asistente no responde; el mailing necesita usuarios y configuración |
| **Control** | Panel operativo (conectados ahora y activos hoy con su tiempo, actividad por día, agenda de 14 días, correo diario y últimos envíos, base de conocimiento, errores del día) → Consumo de IA (tablero) → Logs | Seguimiento del uso y del funcionamiento. Los tres son módulos de la matriz: se dan o quitan por rol. La configuración de IA está en Administración → Configuración |
| **Operación** | Inicio → Calendario → Asistente Virtual (IA) · Notificaciones (campana) | El trabajo diario |

Una sección solo aparece si el rol ve al menos una de sus vistas (Inicio siempre). El encabezado muestra, junto al avatar, el **nombre completo** y el **rol** del usuario.

Roles base (seed `seeds/20261126_insert_datos_iniciales.sql`): el mínimo para arrancar el sistema. Después, el Superadministrador ajusta cada rol desde la matriz. El id es el rango (uso interno de la jerarquía); no se muestra en pantalla.

| Id (rango interno) | Código | Permisos iniciales |
|---|---|---|
| 1 | `superadmin` · Superadministrador | **Todos, siempre** (no se editan). Lo único exclusivo: **ver y restaurar lo eliminado** (usuarios, documentos, hitos) |
| 2 | `admin` · Administrador | **Todo** en Configuración · Correo (SMTP), Configuración · Correo diario, Configuración · Inteligencia artificial, Usuarios, Base de conocimiento, Calendario y mailing, Panel, Consumo de IA, Calendario, Asistente y Notificaciones; **Roles y permisos: todo menos eliminar**. **Sin** Configuración · Aplicación, Archivos adjuntos, Límites de uso ni Logs (se pueden dar desde la matriz). Nunca ve ni restaura eliminados (exclusivo del rol 1) |
| 3 | `colaborador` · Colaborador | Calendario, Asistente y Notificaciones (ver) |

Inicio y Perfil no son módulos: todos los usuarios los tienen.

## Pantalla Admin → Roles y permisos

- **Lista de roles:** del más reciente al más antiguo; los que el usuario puede editar (posteriores al suyo) y el suyo, en solo lectura. Muestra cuántos usuarios tienen cada rol (y si es base o el propio).
- **Matriz:** una fila por módulo y una columna por acción.
  - **Todo:** un clic marca o quita todas las acciones del módulo (ver, crear, editar, eliminar).
  - Marcar crear, editar o eliminar marca **ver**; quitar ver quita las demás. El servidor aplica la misma regla.
  - La matriz solo muestra los módulos y acciones que tiene quien edita: todo lo visible lo puede asignar o quitar. Lo que no tiene no aparece (ni casillas bloqueadas ni avisos). El Superadministrador ve todo.
- **Crear rol:** "+ Nuevo rol" abre la matriz vacía; se escribe el nombre, se marcan los permisos y "Crear rol" lo guarda en un solo paso. El rango (id) lo asigna la base: siempre el siguiente.
- **Al menos un permiso:** sin ningún permiso marcado, el botón "Crear rol" / "Guardar" queda deshabilitado y se muestra el aviso "Marca al menos un permiso…"; el servidor también rechaza crear o guardar un rol sin permisos.
- **Eliminar rol:** solo roles creados (no los base) y sin usuarios asignados.

Qué significa cada acción en los módulos con más de una:

| Módulo | Ver | Crear | Editar | Eliminar |
|---|---|---|---|---|
| Usuarios | Listado | Crear e importar CSV/XLSX | Contraseña, rol, rol operativo, activar/desactivar, acceso a IA | Eliminar usuario |
| Calendario y mailing | Eventos y vista previa | Crear evento y cargar eventos con IA | Editar evento, enviar mailing, probar correo diario (el interruptor, la hora, el asunto y los destinatarios están en Configuración · Correo diario) | Borrar evento o todos |
| Base de conocimiento | Documentos | Subir documento y agregar pregunta sugerida | Reindexar y editar el prompt | Borrar documento o pregunta |
| Configuración · Aplicación / Correo / Correo diario / Archivos adjuntos / Límites de uso / IA | La card en solo lectura | — | Cambiarla y guardarla (cada card con su botón) | — |
| Roles y permisos | Ver la matriz | Crear rol | Guardar permisos | Eliminar rol |

## Reglas

1. **El backend manda.** Cada ruta exige su permiso (`Depends(permiso("admin_usuarios", "crear"))`); sin él responde **403** y deja el intento en Admin → Logs (`AUTH-003`).
2. **Se aplica con un refresh.** Roles y permisos se recargan en cada petición, sin reiniciar y en todas las réplicas.
3. **El menú, los accesos de Inicio y los botones** se arman con los permisos del rol. Los formularios que el rol no puede usar se ocultan solos: la lista sale de las propias rutas (`permisos.rutas_post()`), así que no hay una segunda lista que mantener.
4. **Jerarquía:** se editan los permisos de los roles posteriores al propio (nunca el propio ni el 1), y se asignan a usuarios roles con id igual o mayor al propio; un Superadministrador puede asignar Superadministrador. 
5. **Sin escalamiento:** nadie da ni quita un permiso que no tiene (ni siquiera lo ve en la matriz); los permisos del rol que quien edita no tiene se conservan tal cual.
6. **El Superadministrador no se edita** y conserva siempre todos los permisos: así nunca se pierde el acceso a la instalación.
7. **Ningún rol sin permisos:** un rol debe tener al menos un permiso para crearse o guardarse (la pantalla deshabilita el botón y avisa; el servidor lo rechaza).
8. **Todo lo demás se concede desde la matriz**, también la parte técnica: Configuración tiene un permiso por card (Aplicación, Correo SMTP, Correo diario, Archivos adjuntos, Límites de uso, Inteligencia artificial: ver = la ve en solo lectura, editar = la cambia). Lo único exclusivo del Superadministrador es **ver y restaurar lo eliminado**.
9. **Arranque:** la migración base y los seeds solo dejan lo mínimo para levantar el sistema (los tres roles base y sus permisos por defecto); con la cuenta Superadministrador se crea el Administrador y se ajusta en la matriz lo que cada rol puede hacer.
10. **Auditoría:** cada cambio queda en el log, con los permisos agregados y quitados (`ROL-001`), los roles creados (`ROL-002`) y los eliminados (`ROL-003`).
11. **Permiso por persona:** el interruptor "IA: Activa/Inactiva" de cada usuario sigue funcionando además del permiso del rol.

## Agregar un módulo

1. Agregarlo a `MODULOS` en `app/permisos.py` (código, nombre, grupo, acciones, ruta, ícono, descripción).
2. Proteger sus rutas con `Depends(permiso("<codigo>", "<accion>"))`.
3. Si un rol existente debe tenerlo desde el inicio, crear una migración `insert_` con sus filas en `tbl_rol_permiso`.
