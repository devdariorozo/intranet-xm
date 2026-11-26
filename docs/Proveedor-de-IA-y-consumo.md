# Proveedor de IA y consumo

Dos vistas separadas por responsabilidad (24/11/2026):

| Vista | Menú | Quién | Qué tiene |
|---|---|---|---|
| **Configuración → Inteligencia artificial** (`/admin/configuracion#ia`) | Administración | Permiso *Configuración · Inteligencia artificial* (ver = resumen de solo lectura; editar = la cambia) | Proveedor, llave, URL base, modelos, costos (precio y tasa) y límites por usuario (tope de tokens y alerta de gasto) |
| **Consumo de IA** (`/admin/ia`) | Control | Permiso `admin_ia:ver` | Tablero: proveedor en uso, KPIs del mes, tendencia de 30 días, usuarios que más consumen, consumo por sección y por modelo, alertas de tope y de gasto, y detalle filtrable |

Código: los cálculos están en `app/services/ai_metrics.py` (sin HTML ni petición; dos consultas, sin N+1); el router solo orquesta; los gráficos están en `app/static/js/viz.js` y los presets de proveedor en `app/static/js/ai-provider.js`.

## Proveedores

Cliente `openai` (SDK). **Solo proveedores probados de punta a punta** (chat, streaming, embeddings, carga del calendario con IA y manejo de errores), decidido el 26/11/2026: es mejor pocas opciones que funcionen que muchas sin garantía. Otro proveedor se agrega cuando se desarrolle y pruebe (`ai.PROVEEDORES` y `app/static/js/ai-provider.js`).

| Proveedor | `ai_base_url` | Modelo de chat · embeddings (por defecto) |
|---|---|---|
| OpenAI | `https://api.openai.com/v1` (vacía = OpenAI) | `gpt-4o-mini` · `text-embedding-3-small` |
| Gemini (Google) | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-3.6-flash` · `gemini-embedding-001` |

La URL base no se escribe a mano: la define el proveedor elegido (también al pegar la llave: `sk-` = OpenAI, `AIza`/`AQ.` = Gemini). El servidor rechaza cualquier otra URL ("Proveedor de IA no soportado"). Simulación del 26/11/2026 con llave falsa contra DeepSeek, Groq y Together: sus servicios responden, pero sin una cuenta real no se puede garantizar el chat ni la búsqueda en la base de conocimiento (DeepSeek y Groq no ofrecen embeddings), por eso no se ofrecen.

El cliente se cachea por (API key, URL base) y se reinicia al guardar la configuración.

## Rutas

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/admin/ia` | Tablero de consumo (filtros del detalle: `fu` usuario, `fd`/`fh` desde/hasta, `fs` sección) |
| GET | `/admin/configuracion` | Incluye la card Inteligencia artificial |
| POST | `/admin/configuracion/ia` | Guarda la configuración de IA (permiso `admin_ia_config:editar`) |
| POST | `/admin/configuracion/ia/quitar-llave` | Deja la llave vacía: la IA queda desactivada. **Corregido 24/11/2026:** antes borraba la fila `ai_api_key`, lo que dejaba la configuración inválida (la recarga en caliente la rechazaba y la app no volvía a arrancar) |

## Tablero Consumo de IA

| Bloque | Contenido |
|---|---|
| Proveedor en uso | Nombre, modelo de chat y de embeddings; aviso si no hay llave (nunca muestra la llave) |
| Tokens del mes | Mes, hoy e histórico |
| Costo del mes | **USD** (lo que se paga) y **COP** (equivalente), al mismo nivel, con la tasa usada y el histórico en ambas monedas |
| Usuarios con IA este mes | Cuántos usaron el asistente; cuántos están sin IA (tope alcanzado) y cuántos pasaron la alerta de gasto |
| Tendencia | Consumo por día (30 días) con selector **Tokens · USD · COP** (un solo eje a la vez); la ayuda al pasar el mouse muestra las tres medidas del día; tabla de datos accesible con las tres columnas |
| Top 10 usuarios | Los 10 que más consumen en el mes, en barras, con % del tope y su estado (⚠ alerta · ⛔ sin IA) |
| Por sección / por modelo | Consumo del mes por sección (Chat del asistente, Mejorar riesgo, Carga de eventos con IA) y por modelo |
| Detalle | Últimos 200 registros con filtros, con columnas USD y COP y el total filtrado en ambas monedas |

Animaciones: contadores en los indicadores (el valor final viene del servidor, así que se ve aunque falle el JavaScript), la línea se dibuja al cargar y al cambiar de medida, las barras crecen y las tarjetas entran escalonadas; todo se desactiva con "reducir movimiento" del sistema. Gráficos: color de serie `--series-1` (paleta validada en claro y oscuro, distinto del rojo de marca y del rojo de estado "crítico"); los estados (tope, gasto) van con ícono y texto, nunca solo color.

## Configuración (tabla `settings`)

La card **Configuración → Inteligencia artificial** se ordena en tres bloques:

| Bloque | Campos | Qué hacen |
|---|---|---|
| Proveedor y modelos | Proveedor, llave, URL base, modelo de chat y de embeddings | A qué servicio se conecta el asistente |
| Costos | Precio del proveedor (US$ por 1.000.000 de tokens) y tasa de cambio ($ COP por US$1) | Solo convierten tokens a dólares y pesos en el tablero; no son la recarga ni cambian el funcionamiento |
| Límites por usuario (cada mes, se reinician el día 1) | Tope de consumo (tokens) y alerta de gasto ($ COP) | El tope **bloquea** a ese usuario al llegar; la alerta **solo avisa** en la campana |

Debajo se muestra cuánto cuesta como máximo el tope de cada usuario con los valores escritos, y bajo la alerta a cuántos tokens y a qué porcentaje del tope equivale (ej.: con US$1 por 1M, $4.000 por dólar y tope de 4.000.000 tokens = $16.000, una alerta de $12.000 ≈ 3.000.000 tokens · 75 % del tope). **La alerta debe ser menor que lo que cuesta el tope**: si no, nunca avisaría a tiempo; la pantalla la marca en rojo y el servidor no la guarda. Con precio 0 la alerta debe ser 0. En **Consumo de IA** cada usuario queda en un estado: normal, ⚠ pasó la alerta (sigue con IA) o ⛔ sin IA (llegó al tope, hasta el día 1). Formato de números en toda la app (pantallas, tablero y gráficas): tokens `200.000`, pesos `$200.000`, dólares `US$0,30` (miles con punto, decimales con coma). Los campos aceptan el valor con ese formato y lo van formateando **mientras se escribe** en formato colombiano (es-CO: `data-num="int"` → `200.000`, `data-num="dec"` → `0,3`; `app/static/js/num-input.js`); el servidor acepta el valor con formato.


| Clave | Por defecto | Uso |
|---|---|---|
| `ai_api_key` | vacía | Sin key no hay IA (el asistente usa solo la base de conocimiento). Solo se sobrescribe si se escribe una nueva |
| `ai_base_url` | vacía | URL del proveedor |
| `ai_model` | `gpt-4o-mini` | Modelo de chat |
| `ai_embedding_model` | `text-embedding-3-small` | Modelo de embeddings |
| `ai_price_per_1m_usd` | `0.30` | Precio por millón de tokens, para estimar costo |
| `ai_usd_to_cop` | `4000` | Tasa de cambio |
| `ai_monthly_cost_alert_cop` | `0` | Umbral de alerta mensual por usuario en COP (0 = sin alerta) |
| `ai_monthly_token_limit` | `200000` | Tope mensual de tokens, **igual para cada usuario** (0 = sin límite). Se edita en Configuración → Inteligencia artificial. No hay tope por rol |

## Consumo

- Cada llamada registra en `ai_usage` los tokens que devuelve el proveedor (`feature`: `chat`, `risk`, `calendar_ia`). En streaming, si el proveedor no envía el uso, se estima a ~4 caracteres por token.
- `over_monthly_limit()` suma el consumo del usuario desde el día 1 del mes y bloquea el asistente al llegar al **tope mensual por usuario** (`ai_monthly_token_limit`, 0 = sin límite). Al cruzar el tope o la alerta de gasto se avisa en la campana.
- **Proveedor sin saldo o con la llave inválida:** `ai.reportar_falla()` clasifica el error (429/cuota = sin saldo, 401/403 = llave, 503/alta demanda/tiempo agotado = saturado, otro = caída), avisa en la campana a quienes tienen el Panel (una vez cada 6 h por tipo, enlace a Configuración → IA) y al usuario le muestra un mensaje claro con una referencia (p. ej. «El servicio de IA está muy solicitado… (Referencia: a1b2c3)»). **El error técnico del proveedor nunca se muestra al usuario, en ningún ambiente**: queda en Control → Logs (`IA-001`), buscable por esa referencia. La app espera máximo 90 s por respuesta y reintenta 1 vez. El sistema no se cae: el chat responde con el aviso, la base de conocimiento sigue con búsqueda por palabras y la carga de eventos devuelve el mensaje.
- Costo estimado = tokens / 1.000.000 × precio × tasa.
- El panel de admin (`/admin`) muestra usuarios, eventos, documentos, tokens históricos y del mes, costo y la serie de tokens de los últimos 7 días.

## Observaciones

- La API key se guarda en texto plano en `settings`.
- El costo usa un solo precio para todos los modelos y no distingue tokens de entrada y salida.
- **La tasa COP/USD es fija** (`ai_usd_to_cop`, se cambia en Configuración → Inteligencia artificial), no la TRM del día: los valores en COP son una estimación y conviene actualizarla cuando la TRM cambie mucho. Cada fila del top 10, por sección y por modelo muestra el costo en USD y COP.
- Los embeddings remotos no se registran en el consumo.
- El tablero lee **todo** el histórico de `ai_usage` en cada carga (el tablero solo las columnas necesarias); con mucho volumen convendría agregar por día en SQL.
