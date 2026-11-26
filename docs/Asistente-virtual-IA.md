# Asistente virtual (IA)

Chat sobre la base de conocimiento de XM ISA, con respuesta en streaming, documentos adjuntos, mejora de riesgos, historial y descarga en PDF. La recuperación de información está en [Base-de-conocimiento.md](Base-de-conocimiento.md) y el proveedor en [Proveedor-de-IA-y-consumo.md](Proveedor-de-IA-y-consumo.md).

## Rutas (permiso `asistente:ver`)

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/asistente` | Pantalla del chat: sugerencias activas, últimos 20 mensajes del usuario, tokens consumidos en el mes, si la IA está configurada y si el usuario tiene acceso |
| POST | `/asistente/stream` | Envía la pregunta (y opcionalmente un documento) y devuelve la respuesta en streaming |
| POST | `/asistente/limpiar` | Borra el historial del usuario (botón **Limpiar conversación**) |
| POST | `/asistente/descargar` | Descarga una respuesta como PDF (`respuesta_asistente.pdf`) |

## `POST /asistente/stream`

Formulario `multipart`: `message`, `mode` (`ask` o `risk`) y `file` (opcional).

Validaciones, en orden y sin gastar tokens:

1. Sin mensaje ni archivo → "Escribe una pregunta o adjunta un documento".
2. Mensaje fuera de las reglas (largo, Mejorar riesgo) → el motivo (`ai.validar_mensaje`, ver *Reglas del mensaje*).
3. Extensión fuera de `asistente_adjunto_tipos` (por defecto `.pdf,.docx,.doc,.txt,.md`) → "Tipo de archivo no permitido…".
4. Adjunto vacío, mayor a `asistente_adjunto_max_mb` (por defecto **10 MB**) o cuyo contenido no corresponde a la extensión → se rechaza. Texto extraído mayor a **60.000 caracteres** → se trunca.
5. Adjunto sin texto legible y sin mensaje → "No pude leer el documento adjunto…".
6. Usuario con `ai_access = false` → mensaje de acceso desactivado.
7. Usuario sobre el tope mensual de tokens → mensaje de tope alcanzado (`IA-005` en Logs y alerta en la campana de quienes ven el Panel).

Luego:

- Guarda el mensaje del usuario en `chat_messages` (con el adjunto solo se guarda `[Documento adjunto: nombre]`).
- Si hay adjunto, su texto va dentro de la pregunta y el prompt del sistema agrega una **excepción por adjunto** para que lo use como fuente ("Fuente: documento adjunto"). Sin pregunta, pide "resumen y esquema de acta general".
- Contexto: los últimos 4 mensajes del historial.
- **Base de conocimiento por documento (26/11/2026):** se buscan los 8 fragmentos más parecidos a la pregunta y, con ellos, los documentos relacionados (también cualquier otro cuyo mejor fragmento puntúe al menos el 80 % del mejor). Un documento **corto** (hasta 6.000 caracteres, ~3 páginas, como los prompts de historia de usuario, señales o acta) va **completo**; de uno largo van sus partes relevantes. Cada bloque lleva el nombre del documento y el total se limita a 16.000 caracteres (~4.000 tokens por pregunta). Constantes en `app/services/ai.py` (`_RAG_K`, `_RAG_CERCANIA`, `_DOC_COMPLETO_CHARS`, `_RAG_MAX_CHARS`).
- `mode = risk` → `ai.improve_risk()`: reescribe el riesgo con la estructura causa–evento–consecuencia, responsable, fecha y causa raíz (`feature = risk`, respuesta completa que se emite palabra por palabra).
- `mode = ask` → `ai.answer_stream()`: OpenAI `chat.completions` con `stream=True`, `temperature=0.2`, `max_tokens=MAX_TOKENS_RESPUESTA` (4096, en `app/services/ai.py`). Si la respuesta se corta por longitud, se agrega el aviso "⚠️ La respuesta se cortó por longitud. Escribe «continúa» para seguir…" y queda `IA-004` en Logs.
- Respuesta `text/plain` por partes. Al final, tras el separador `\x1f`, van las fuentes (títulos de documentos). Cabeceras `X-Accel-Buffering: no` y `Cache-Control: no-cache` para que el proxy no acumule.
- Guarda la respuesta del asistente con sus fuentes.
- Error del proveedor → mensaje claro con una referencia (`ai.reportar_falla`). **En ningún ambiente** se muestra al usuario el detalle técnico: queda en Logs (`IA-001`) con esa referencia y como alerta en la campana.

Sin API key configurada: devuelve el fragmento más relevante de la base de conocimiento (hasta 1.500 caracteres) o un aviso para configurar el proveedor.

## Front (`app/static/js/app.js`)

- **Reglas del mensaje (pantalla y servidor, `ai.validar_mensaje`; se revisan antes de llamar a la IA, sin gastar tokens):** toda pregunta escrita máximo `asistente_max_caracteres` (por defecto **4.000 caracteres**; lo más largo va como adjunto). **Mejorar riesgo** se habilita solo con `riesgo_min_palabras` o más (por defecto **3 palabras**, de 2 letras o más), si el texto **no termina en "?"** (eso es una pregunta: usar Enviar), con máximo `riesgo_max_caracteres` (por defecto **1.500 caracteres**) y **sin adjunto**. Los tres se cambian en Configuración → Límites de uso. El botón apagado explica el motivo al pasar el mouse; si alguien envía la petición directo al servidor, recibe el mismo mensaje.
- **Botones:** *Enviar* (pregunta o instrucción al asistente; con texto o adjunto) y *Mejorar riesgo* (escudo; reescribe el texto como riesgo XM). La burbuja del usuario lleva la etiqueta con el mismo escudo, también en el historial.
- **Limpiar conversación** (ícono de borrador, arriba del chat): deshabilitado si no hay conversación ("No hay conversación para limpiar"); se habilita al enviar el primer mensaje. Pide confirmación ("Se borran tus mensajes y las respuestas de esta pantalla. No se puede deshacer.") y borra el historial del usuario (`POST /asistente/limpiar`).
- **Reinicio por cambios en la base de conocimiento (acuerdo con el cliente, 26/11/2026):** si se sube, reindexa, restaura o elimina un documento después de iniciada la conversación de un usuario, esta se borra la próxima vez que entra al asistente (o al enviar su siguiente mensaje) y ve el aviso "Se actualizó la base de conocimiento: la conversación se reinició para responder con la información nueva". Debajo del botón queda la nota fija "Cuando se cargan o actualizan documentos en la base de conocimiento, la conversación se reinicia sola". Lógica: `ai.reiniciar_si_cambio_kb()` compara el primer mensaje del usuario con el último cambio de la base (`kb_documents.updated_at` / `deleted_at`).

- **Adjuntar (estilo mensajería):** un clip junto al campo de texto (tooltip "Adjuntar documento") abre un panel para **arrastrar o elegir** el archivo; también se puede soltar sobre todo el chat. Antes de enviar se valida en la pantalla: formato (`asistente_adjunto_tipos`), que no esté vacío y el tamaño máximo (`asistente_adjunto_max_mb`); ambos se cambian en Configuración → Archivos adjuntos. Si no cumple, sale la alerta "no es un formato permitido" (o el peso) y **no se envía nada**; si cumple, queda una ficha con nombre y tamaño (× para quitarla) y se procesa al pulsar Enviar.
- El servidor repite la validación (formato, tamaño y que el contenido corresponda a la extensión: un `.pdf` que no es PDF se rechaza) **sin llamar a la IA** y sin guardar nada en el historial.

`send()` hace `fetch` a `/asistente/stream`, lee el cuerpo con `getReader()`, acumula el texto sin mostrarlo, al terminar lo convierte de Markdown a HTML y agrega "Fuentes", "Copiar" y "Descargar PDF".

Manejo de errores (`chatErrorText`):
- Respuesta no OK, redirección o contenido que no es `text/plain` (por ejemplo, el HTML de un 503 del ingress) → mensaje claro según el caso: sesión vencida, adjunto demasiado grande o "El asistente no está disponible en este momento (503)…". Nunca pinta el HTML de la página de error.
- Si la conexión se corta a mitad de la respuesta → conserva lo recibido y avisa que se interrumpió.
- Sin conexión → "No se pudo conectar con el asistente…".

## Observaciones

- **Corregido (DevTeam 1837, H2):** el HTML del 503 ya no se pinta en el chat, y el adjunto ya no se envía a los embeddings: la búsqueda en la base de conocimiento usa solo lo que el usuario escribió (máx. 2.000 caracteres). Antes el adjunto completo (hasta 60.000 caracteres) iba a OpenAI, que lo rechazaba por superar 8.192 tokens; la app cargaba entonces el modelo local y el pod de QA (512 MiB) se reiniciaba por memoria (OOMKilled).
- **Registro de errores (24/11/2026):** todo error del proveedor de IA en el chat queda en el log (Grafana) como `[asistente] error del proveedor de IA (usuario <id>, modo <modo>): <tipo>: <mensaje>`. Al usuario nunca se le muestra el detalle técnico, en ningún ambiente: ve un mensaje claro con una referencia para buscarlo en Logs (`IA-001`); la configuración se revisa en **Configuración → Inteligencia artificial**. Los fallos de embeddings quedan como `[embeddings] proveedor remoto falló …`.
- El endpoint es síncrono y la app corre con un solo proceso: mientras un streaming largo (adjunto grande + respuesta) está en curso, compite con las demás peticiones.
- Un adjunto de hasta 60.000 caracteres (~15.000 tokens) entra completo al prompt en cada consulta.
- Si el streaming se corta a mitad, la respuesta parcial no se guarda en el historial.
