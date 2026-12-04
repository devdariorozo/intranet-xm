# Registro de eventos (logs)

Estándar de logs de PULSE: un formato único, un archivo plano por día y la misma línea en la salida estándar (Grafana). Código: `app/logs.py`.

## Formato: una línea por evento

```
2026-11-24 07:30:02 -05:00 | ERROR | correo.envio | MAIL-003 | Asunto: Puntos de Control · 2 destinatario(s) · smtp.gmail.com:587/starttls → SMTPAuthenticationError… | Acción: Revisar servidor, usuario y contraseña de aplicación… | ref=7f3a9c
```

| # | Campo | Contenido |
|---|---|---|
| 1 | Fecha y hora | Hora de Colombia (`-05:00`) |
| 2 | Nivel | `INFO` (informativo) · `WARN` (funciona, pero algo requiere atención) · `ERROR` (falló una operación) · `CRITICAL` (la app o una función completa no opera) |
| 3 | Módulo | Dónde ocurrió: `arranque`, `http`, `scheduler`, `config.sync`, `db.pool`, `acceso.login`, `correo.envio`, `correo.diario`, `ia.chat`, `ia.embeddings`, `kb.indexar`, `seed` |
| 4 | Código | Identifica el tipo de evento; ver [catálogo](#catálogo-de-códigos) |
| 5 | Qué pasó | Detalle, con el tipo de error y su mensaje |
| 6 | Acción | Qué hacer para resolverlo (sale del catálogo); `-` si es informativo |
| 7 | Referencia | `ref=` de 6 caracteres. En un error 500 el usuario ve esta referencia y soporte la busca |

Reglas:
- Siempre una sola línea: los saltos de línea se reemplazan por `⏎` y el carácter `|` por `/`.
- Nunca se registran contraseñas ni llaves. Los correos se enmascaran (`r***@dominio.com`).
- Un fallo al escribir el archivo no tumba la app: queda un aviso en la salida de errores.

## Archivos

- Carpeta `data/logs/`, un archivo por día: **`intranet-xm-AAAA-MM-DD.log`** (ej. `intranet-xm-2026-11-24.log`).
- A la medianoche (hora de Colombia), el primer evento del nuevo día abre su archivo.
- Retención: clave `log_retention_days` de `settings` (inicial **30**, de 1 a 365; seed `seeds/20261126_insert_datos_iniciales.sql`). Al abrir el archivo de un nuevo día se borran los más antiguos. Cambia sin reiniciar.
- **QA/PRO: `data/` debe ser un volumen persistente** (Cloud). Sin volumen, los archivos y las imágenes subidas (`data/uploads`) se pierden al reiniciar el pod, justo cuando más se necesitan. Con más de una réplica, cada pod escribe sus propios archivos. Grafana siempre recibe la salida estándar como respaldo.

Consulta rápida en el servidor:

```bash
grep "| ERROR |\|| CRITICAL |" data/logs/intranet-xm-2026-11-24.log    # errores del día
grep "ref=7f3a9c" data/logs/intranet-xm-*.log                         # buscar una referencia
tac data/logs/intranet-xm-2026-11-24.log | head -50                     # lo más reciente primero
```

En Grafana (Loki), filtrar por el código: `|= "| MAIL-003 |"`.

## Vista Control → Logs (permiso `admin_logs:ver`)

`/admin/logs`, en el menú de administración.

Arriba de la tabla, una **lectura del día que responde a los filtros** (día, nivel y búsqueda):

| Bloque | Qué muestra |
|---|---|
| Indicadores | Eventos (del día o filtrados), errores y críticos, advertencias (e informativos) y el último error con su hora y código (clic = filtrar por ese código). Números con contador animado |
| Eventos por hora | Columnas de 0 a 23 h para ver cuándo se concentran los eventos |
| Códigos más frecuentes | Barras con título y acción sugerida en la ayuda; clic = filtrar por el código. Debajo, los módulos con más eventos |

Cálculo: `logs.resumen(dia, niveles, texto)` en `app/logs.py`.

| Control | Qué hace |
|---|---|
| Día | Archivos disponibles, del más reciente al más antiguo |
| Nivel | `INFO`, `WARN`, `ERROR`, `CRITICAL`, con el conteo del día de cada uno; sin marcar = todos |
| Buscar | Texto en cualquier campo: código, módulo, mensaje o ref |
| Líneas | 50, 200, 500 o 1000 eventos, del más reciente al más antiguo |
| Clic en un código | Filtra ese tipo de evento; al pasar el mouse muestra su descripción |
| Descargar .log | Archivo completo del día (`intranet-xm-AAAA-MM-DD.log`) |
| Catálogo de códigos | Al final de la página: qué significa cada código y cómo resolverlo |

Rutas: `GET /admin/logs?dia=AAAA-MM-DD&nivel=ERROR&q=MAIL-003&n=200` · `GET /admin/logs/descargar?dia=AAAA-MM-DD`. La fecha se valida (no acepta rutas), así que solo se leen archivos de `data/logs/`.

## Catálogo de códigos

Fuente: `CODES` en `app/logs.py` (esta tabla debe coincidir). Código nuevo: agregarlo en ambos lugares con su acción.

| Código | Evento | Acción sugerida |
|---|---|---|
| `SYS-001` | Aplicación iniciada | Informativo |
| `SYS-002` | El scheduler no pudo iniciar | Revisar el error en esta línea; sin scheduler no sale el correo diario ni se sincroniza la configuración. Reiniciar el pod; si persiste, escalar a desarrollo |
| `SYS-003` | Falló una tarea programada | Revisar el detalle; la tarea se reintenta en su siguiente ejecución |
| `SYS-004` | Configuración inválida o incompleta: la app no arranca | Aplicar las migraciones pendientes (python -m app.migrate --status) o corregir el valor indicado en la tabla settings |
| `SYS-500` | Error no controlado en una petición | Buscar el ref que vio el usuario; reportar a desarrollo con esta línea |
| `CFG-001` | Configuración recargada en caliente | Informativo |
| `CFG-002` | Cambio de configuración rechazado por inválido | Corregir el valor indicado en la tabla settings o desde Admin → Configuración |
| `CFG-003` | No se pudo leer la configuración (base de datos) | Verificar la conexión a la base; la app conserva la última configuración válida |
| `DB-001` | Pool de conexiones configurado | Informativo |
| `DB-002` | Pool ajustado al tope de 20 conexiones | Revisar db_pool_size + db_max_overflow en settings (máximo 20) |
| `AUTH-001` | Inicio de sesión fallido | Si se repite para el mismo usuario, verificar si es un intento indebido |
| `AUTH-004` | No hay ningún Superadministrador activo | Asignar el rol por base de datos: UPDATE users SET rol_id = 1 WHERE email = '...' (docs/Autenticacion-y-sesion.md) |
| `AUTH-005` | Inicio de sesión | Informativo |
| `AUTH-008` | Cuenta bloqueada por intentos fallidos de inicio de sesión | Si no fue el titular, puede ser un intento de adivinar la contraseña: revisar AUTH-001 de esa cuenta. Se desbloquea sola al vencer el tiempo o desde Usuarios → Desbloquear |
| `AUTH-009` | Cuenta desbloqueada por un administrador | Informativo |
| `AUTH-010` | Sesión cerrada por el usuario (Cerrar sesión) | Informativo |
| `AUTH-011` | Sesión cerrada por inactividad | Informativo. El tiempo se ajusta en Configuración → Aplicación → Cierre de sesión |
| `AUTH-012` | Sesión cerrada al cerrar la intranet o el navegador | Informativo. Se desactiva en Configuración → Aplicación → Cierre de sesión |
| `AUTH-013` | Sesiones cerradas por desactivar, eliminar o cambiar la contraseña del usuario | Informativo |
| `AUTH-007` | Envío doble rechazado (misma acción mientras la anterior seguía en proceso) | Normal si fue un doble clic; si se repite mucho del mismo usuario, revisar |
| `AUTH-006` | Petición rechazada por protección CSRF | Si es un usuario real, que recargue la página; si se repite desde otro sitio, puede ser un intento de ataque |
| `AUTH-003` | Acceso denegado por rol o permiso | Si no es un error de navegación, revisar quién intentó y por qué; los permisos se ajustan en Administración → Roles y permisos |
| `AUTH-002` | No hay ningún administrador activo | Crear o reactivar un admin por base de datos (docs/Autenticacion-y-sesion.md) |
| `ROL-001` | Permisos de un rol actualizados | Informativo |
| `ROL-002` | Rol creado | Informativo |
| `ROL-003` | Rol eliminado | Informativo |
| `ROL-004` | Un usuario se bajó a sí mismo de rol | Informativo |
| `USR-001` | Usuario eliminado | Informativo |
| `USR-002` | Usuario restaurado | Informativo |
| `USR-003` | Contraseña asignada por un administrador | Informativo |
| `USR-005` | Importación de usuarios rechazada (archivo inválido) | Revisar el formato: .csv UTF-8 o .xlsx con email, full_name, role, operative_role, password |
| `USR-006` | Carga masiva de usuarios (creados y filas rechazadas) | Informativo |
| `USR-007` | Correo de un usuario cambiado por un administrador | Informativo |
| `USR-004` | Acceso de un usuario activado o desactivado | Informativo |
| `MAIL-001` | Correo enviado | Informativo |
| `MAIL-002` | Correo guardado como mockup (SMTP sin configurar) | Configurar usuario y contraseña en Admin → Configuración → Correo (SMTP) |
| `MAIL-003` | Falló el envío de correo | Revisar servidor, usuario y contraseña de aplicación en Admin → Configuración → Correo; ver detalle en mail_log |
| `MAIL-010` | Correo diario pausado | Informativo |
| `MAIL-013` | Correo diario: hoy no hay eventos en el calendario | Informativo |
| `MAIL-014` | Correo diario enviado a mano (botón Enviar correo diario) | Informativo |
| `MAIL-017` | Prueba de conexión SMTP correcta | Informativo |
| `MAIL-018` | Prueba de conexión SMTP fallida | Revisar servidor, puerto, seguridad, usuario y contraseña en Configuración → Correo |
| `MAIL-019` | Correo diario reprogramado (cambió la hora configurada) | Informativo |
| `MAIL-016` | Mailing repetido rechazado (mismo envío antes del tiempo configurado) | Normal si se pulsó Enviar varias veces |
| `MAIL-015` | Correo diario ya enviado hoy por otra instancia (no se repite) | Informativo |
| `MAIL-011` | Correo diario sin destinatarios configurados | Elegir los destinatarios en Configuración → Correo diario |
| `MAIL-012` | Destinatarios del correo diario inactivos | Revisar los destinatarios en Configuración → Correo diario |
| `IA-001` | Error del proveedor de IA (chat o carga de eventos) | Revisar llave, modelo y saldo en Configuración → Inteligencia artificial; 401/403 = llave inválida, 429 = sin saldo, cuota o límite, 5xx = caída del proveedor. Se avisa en la campana |
| `IA-004` | Respuesta del asistente cortada por longitud | El modelo agotó el cupo de salida (incluye su razonamiento interno). Si se repite, revisar MAX_TOKENS_RESPUESTA en app/services/ai.py |
| `IA-005` | Usuario bloqueado por su tope mensual de tokens | Si necesita más, subir el tope en Configuración → Inteligencia artificial; se renueva el día 1 |
| `IA-002` | Falló el cálculo de embeddings (búsqueda por palabras) | 403 = la llave no tiene permiso del modelo de embeddings: habilitarlo en la cuenta de OpenAI; luego Reindexar todos en Admin → Base de conocimiento |
| `IA-003` | Falló el modelo local de embeddings (solo desarrollo) | Verificar que sentence-transformers esté instalado |
| `KB-002` | Documento eliminado | Informativo |
| `KB-003` | Documentos restaurados | Informativo |
| `CAL-001` | Hitos del calendario eliminados | Informativo |
| `CAL-002` | Hitos del calendario restaurados | Informativo |
| `KB-001` | Documento indexado sin embeddings | Cuando OpenAI responda, usar Reindexar en Admin → Base de conocimiento |

## Qué cubre

| Evento | Código |
|---|---|
| Arranque correcto · configuración inválida (no arranca) | `SYS-001` · `SYS-004` |
| Error no controlado en una petición (el usuario ve la referencia) | `SYS-500` |
| Scheduler sin iniciar · tarea programada con error | `SYS-002` · `SYS-003` |
| Recarga, rechazo o fallo de lectura de la configuración | `CFG-001` · `CFG-002` · `CFG-003` |
| Login fallido · sin administradores activos · acceso denegado por rol o permiso · sin Superadministrador activo · inicio de sesión · CSRF · envío doble · cuenta bloqueada · cuenta desbloqueada · cierre de sesión (salida, inactividad, navegador cerrado, usuario desactivado) | `AUTH-001` · `AUTH-002` · `AUTH-003` · `AUTH-004` · `AUTH-005` · `AUTH-006` · `AUTH-007` · `AUTH-008` · `AUTH-009` · `AUTH-010` · `AUTH-011` · `AUTH-012` · `AUTH-013` |
| Cada correo: enviado, mockup o error · mailing repetido rechazado | `MAIL-001` · `MAIL-002` · `MAIL-003` · `MAIL-016` |
| Prueba de conexión SMTP: correcta o fallida | `MAIL-017` · `MAIL-018` |
| Correo diario: pausado, sin destinatarios, destinatarios inactivos, sin eventos hoy, enviado a mano, ya enviado por otra instancia, reprogramado | `MAIL-010` · `MAIL-011` · `MAIL-012` · `MAIL-013` · `MAIL-014` · `MAIL-015` · `MAIL-019` |
| IA: error del proveedor, embeddings fallidos, modelo local fallido, respuesta cortada por longitud, usuario en su tope mensual | `IA-001` · `IA-002` · `IA-003` · `IA-004` · `IA-005` |
| Documento indexado sin embeddings · documento eliminado (lógico) · restaurado | `KB-001` · `KB-002` · `KB-003` |
| Hitos eliminados (lógico) · restaurados | `CAL-001` · `CAL-002` |
| Usuario eliminado (lógico), restaurado, contraseña asignada, acceso activado o desactivado, importación rechazada | `USR-001` · `USR-002` · `USR-003` · `USR-004` · `USR-005` |
| Permisos de un rol actualizados · rol creado · rol eliminado · usuario que se baja de rol | `ROL-001` · `ROL-002` · `ROL-003` · `ROL-004` |

## Observaciones

- La vista muestra los archivos del pod que atiende la petición: con más de una réplica, cada una tiene los suyos (Grafana reúne todos).
- `python -m app.migrate` sigue escribiendo en consola con su propio formato (es una herramienta de línea de comandos, no parte de la app en ejecución).
