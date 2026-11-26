# Documentación por funcionalidad

| Documento | Qué cubre |
|---|---|
| [Autenticacion-y-sesion.md](Autenticacion-y-sesion.md) | Login, sesión por cookie, roles, política de contraseñas, `/health` |
| [Usuarios-y-perfil.md](Usuarios-y-perfil.md) | Administración de usuarios, importación CSV/XLSX, perfil, avatar y contraseña |
| [Calendario-inteligente.md](Calendario-inteligente.md) | Inicio, vista mensual L–V, categorías y festivos |
| [Administracion-del-calendario.md](Administracion-del-calendario.md) | CRUD de eventos y carga de eventos con IA |
| [Mailing-del-calendario.md](Mailing-del-calendario.md) | Envío manual y envío automático diario (a la hora configurada, por defecto 07:30) |
| [Correo-SMTP.md](Correo-SMTP.md) | Proveedores SMTP, envío, mockup y `mail_log`; paso a paso para probar envíos reales con Gmail |
| [Asistente-virtual-IA.md](Asistente-virtual-IA.md) | Chat en streaming, adjuntos, mejora de riesgos, historial y PDF |
| [Base-de-conocimiento.md](Base-de-conocimiento.md) | Carga de documentos, extracción, embeddings, búsqueda, prompt y sugerencias |
| [Proveedor-de-IA-y-consumo.md](Proveedor-de-IA-y-consumo.md) | Proveedor, modelos, tope de tokens, costos y panel de consumo |
| [Configuracion-general.md](Configuracion-general.md) | `.env` frente a la tabla `settings`, sus claves, actualización en caliente, pool y uso de conexiones |
| [Roles-y-permisos.md](Roles-y-permisos.md) | Matriz de permisos por rol y módulo (ver, crear, editar, eliminar, "Todo"), roles con jerarquía por id, menú e Inicio según permisos |
| [Notificaciones.md](Notificaciones.md) | Notificaciones in-app y alertas del sistema (campana) |
| [Registro-de-eventos.md](Registro-de-eventos.md) | Estándar de logs: formato de línea, archivo diario `intranet-xm-AAAA-MM-DD.log`, retención, volumen, vista Admin → Logs y catálogo de códigos con su solución |
| [Base-de-datos.md](Base-de-datos.md) | Tablas, creación sin migraciones, migraciones (`migraciones/`), seeds, base local y copia de QA |
| [Cumplimiento-politicas.md](Cumplimiento-politicas.md) | Estado frente a las políticas de desarrollo de Montechelo |

Cada documento cierra con **Observaciones**: comportamientos, límites o riesgos encontrados en el código.
