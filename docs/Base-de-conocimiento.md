# Base de conocimiento

Documentos que el asistente usa como fuente (RAG): carga, extracción de texto, fragmentación, embeddings, búsqueda, prompt del sistema y sugerencias (`/admin/kb`). Según el permiso `admin_kb` en [Roles y permisos](Roles-y-permisos.md): ver, crear (subir documento, agregar pregunta), editar (reindexar, prompt) y eliminar.

## Rutas

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/admin/kb` | Documentos con número de fragmentos y cuántos tienen embedding, sugerencias y prompt del sistema |
| POST | `/admin/kb/subir` | Sube e indexa un documento (título opcional) |
| POST | `/admin/kb/{id}/borrar` | Borrado lógico del documento (`deleted_at`); sus fragmentos se conservan |
| POST | `/admin/kb/{id}/reindexar` | Regenera fragmentos y embeddings de un documento |
| POST | `/admin/kb/reindexar-todo` | Reindexa todos los documentos |
| POST | `/admin/kb/prompt` | Guarda el prompt del sistema (`chat_system_prompt`) |
| POST | `/admin/kb/sugerencia` | Agrega una pregunta rápida |
| POST | `/admin/kb/sugerencia/{id}/borrar` | Borra una pregunta rápida |


## ¿Cuándo reindexar? (estado de cada documento)

Cada fragmento guarda con qué modelo se calculó su huella (`kb_chunks.embedding_model`). La pantalla lo compara con el modelo de embeddings configurado y muestra arriba un resumen ("Todo al día" o "N documento(s) necesitan reindexar") y, en la columna **Búsqueda**, el estado de cada documento (el detalle aparece al pasar el mouse):

| Estado | Qué significa | Qué hacer |
|---|---|---|
| ✔ Al día | Indexado con el modelo actual: el asistente lo encuentra por significado | Nada |
| Reindexar · Sin huella | La IA no respondió al subirlo: solo se encuentra por palabras exactas | Reindexar cuando la IA esté disponible |
| Reindexar · Incompleta | Algunos fragmentos sin huella | Reindexar |
| Reindexar · Otro modelo | Se indexó con otro proveedor/modelo (p. ej. OpenAI) y hoy se usa otro (p. ej. Gemini): sus huellas no son comparables con las de la pregunta (si la dimensión cambia, la búsqueda lo ignora; si coincide, lo compara con resultados poco fiables) | Reindexar (o **Reindexar todos** tras cambiar de proveedor) |
| Reindexar · Modelo desconocido | Se indexó antes de registrar el modelo | Reindexar una vez |
| Volver a subir · Sin texto | No se pudo leer texto del archivo | Subirlo de nuevo |
| Por palabras | No hay proveedor de IA configurado | Configurar la IA y reindexar todos |

La columna **Original** dice si el archivo está guardado (Reindexar lo relee con sus enlaces) o si hay que volver a subirlo para recuperarlos.

## Pantalla (estándar del sistema, 25/11/2026)

- **Documentos del asistente** (del más reciente al más antiguo): título, archivo, fragmentos, estado de la búsqueda (ver [¿Cuándo reindexar?](#cuándo-reindexar-estado-de-cada-documento): ✔ Al día · Reindexar · … · Volver a subir · Por palabras) y fecha.
- **Indexar** = partir el documento en fragmentos y calcular su huella de búsqueda (embedding) para que el asistente lo encuentre por significado. Lo hace solo al subirlo.
- **Archivo original** (desde el 25/11/2026, tabla `tbl_kb_archivo`; tipos y tamaño según `kb_archivo_tipos` y `kb_archivo_max_mb`, por defecto 20 MB, en Configuración → Archivos adjuntos): al subir un documento se guarda el archivo tal cual. Columna **Original**: ✔ Guardado o ⚠ Volver a subir (documentos cargados antes). Acción **Descargar**.
- **Reindexar** (ícono ⟳): vuelve a leer el **archivo original** (hipervínculos de Word y PDF incluidos) y recalcula la huella; sin original, rearma el texto guardado y avisa que hay que volver a subirlo para recuperar enlaces. **Reindexar todos**, de todos.
- **PDF**: además del texto se extraen los hipervínculos (anotaciones) y se agregan al contenido, para que el asistente pueda devolverlos. Reindexar sirve cuando quedó "Sin huella" (la IA no respondía) o se cambió el modelo.
- **Eliminar** (ícono 🗑, con confirmación): **borrado lógico** (`kb_documents.deleted_at`); el asistente deja de usarlo de inmediato y sus fragmentos se conservan. Solo el **Superadministrador** ve la pestaña **Eliminados** y restaura en lote (`POST /admin/kb/restaurar`). Log: `KB-002`, `KB-003`.
- Preguntas sugeridas: el listado de administración va del más reciente al más antiguo; el asistente las muestra en su propio orden. "Eliminar" en una pregunta es definitivo (así lo dice su confirmación).

## Extracción de texto (`app/services/documents.py`)

| Formato | Cómo |
|---|---|
| PDF | Tres motores (pypdf, pdfminer.six si está instalado, PyMuPDF); se queda con el texto más largo. PDF escaneado sin OCR → vacío |
| DOCX | Párrafos y tablas con python-docx. Los **hipervínculos** se agregan como `texto (URL)` leyendo `w:hyperlink` y sus relaciones (desde el 27/10/2026) |
| DOC | `antiword` si está instalado; si es un DOCX renombrado, se procesa como DOCX; si no, extracción cruda UTF-16 |
| TXT / MD | Decodificación UTF-8 / Latin-1 |

Sin texto extraíble → no crea el documento y avisa.

## Indexación (`ai.index_document`)

1. Borra los fragmentos anteriores del documento.
2. Fragmenta el texto en trozos de ~900 caracteres con 150 de traslape.
3. Calcula embeddings (`ai._embed`):
   - Primero con el proveedor remoto (`ai_embedding_model`, por defecto `text-embedding-3-small`, 1536 dimensiones).
   - Si falla o no hay API key, **solo en desarrollo** (`app_env = development`), con el modelo **local** `paraphrase-multilingual-MiniLM-L12-v2` (`sentence-transformers` + `torch`, 384 dimensiones, gratis y sin red). En QA/PRO el fragmento se guarda sin embeddings.
   - Si ambos fallan, guarda el fragmento sin embedding.
4. Guarda cada fragmento con su vector en JSON (`kb_chunks.embedding`).

## Búsqueda (`ai.retrieve_with_sources`)

1. Carga **todos** los fragmentos de la base.
2. Si alguno tiene embedding: calcula el embedding de la pregunta y la similitud coseno contra cada fragmento **de la misma dimensión**; los de otra dimensión se ignoran.
3. Si no hay ninguno comparable: búsqueda léxica (términos de 2+ letras sin palabras vacías ni de acción, con peso ×5 si el término está en el título del documento).
4. Devuelve los 6 mejores (`_RAG_K`), recortados a 1.200 caracteres, y los títulos como fuentes.

El prompt del sistema pide incluir enlaces y URLs del contexto cuando sean relevantes y cerrar con "Fuente: <documento>".

## Observaciones

- Documentos subidos **antes del 25/11/2026** no tienen archivo original: Reindexar rearma el texto desde los fragmentos guardados y, si se subieron antes del cambio de hipervínculos (27/10/2026), siguen sin URLs: hay que **volver a subirlos** (columna Original: ⚠ Volver a subir).
- La búsqueda filtra por **dimensión del vector**, no por modelo: compara solo los fragmentos de la misma dimensión que la pregunta (p. ej. OpenAI 1536 vs. local 384) y deja fuera los demás. Dos modelos con la misma dimensión se compararían entre sí; por eso la pantalla marca **Reindexar · Otro modelo** (con `kb_chunks.embedding_model`) y hay que reindexar tras cambiar de proveedor o modelo.
- Cada consulta carga y compara todos los fragmentos en Python: el tiempo crece con el tamaño de la base.
- El modelo local carga `torch` en memoria (~700 MB más de RAM). Por eso **nunca se carga en QA/PRO** (solo con `app_env = development`) y, aun en desarrollo, **solo si la base ya está indexada con él (384) o está vacía**. Así, recargar todos los documentos en QA/PRO con OpenAI fallando no tumba el pod: quedan con el estado *Reindexar · Sin huella* y se reindexan cuando OpenAI responda (DevTeam 1837, 24/11/2026). Regla anterior: si los fragmentos son de OpenAI (1536) y el proveedor falla (por ejemplo, el 403 de QA desde el 30/10), la consulta pasa a búsqueda léxica y un documento nuevo se guarda sin embeddings, en vez de cargar el modelo y mezclar dimensiones (DevTeam 1837, H2).
- El costo de los embeddings remotos no se registra en `ai_usage`.
