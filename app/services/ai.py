"""Capa de IA: cliente LLM multi-proveedor, indexación de la KB con embeddings,
recuperación selectiva (RAG ligero), citación de fuentes y respuesta en streaming.

La configuración efectiva combina el .env con overrides guardados por el admin en
la tabla `settings` (clave `ai_*`), de modo que la API key/proveedor/modelo se pueden
cambiar desde la interfaz sin reiniciar. Registra el consumo de tokens.
"""
import json
import math
import re
from datetime import date
from typing import List, Optional, Tuple

from sqlmodel import Session, select

from .. import appsettings, logs
from ..database import release
from ..models import KBChunk, KBDocument, AIUsage, documentos_vigentes

_clients: dict = {}


# --------------------------------------------------------------------------- #
# Configuración efectiva (env + overrides de BD)
# --------------------------------------------------------------------------- #
def effective_config(session: Optional[Session] = None) -> dict:
    """Configuración del proveedor desde el snapshot en memoria (appsettings).
    `session` se conserva en la firma por compatibilidad; no se consulta la base."""
    return {
        "api_key": appsettings.get("ai_api_key"),
        "base_url": appsettings.get("ai_base_url"),
        "model": appsettings.get("ai_model"),
        "embedding_model": appsettings.get("ai_embedding_model"),
    }


# Espera máxima a la IA (segundos sin recibir datos) y reintentos ante fallas
# transitorias. 90 s cubren a los modelos que "razonan" antes de escribir.
IA_TIMEOUT_S = 90.0
IA_REINTENTOS = 1


def ai_enabled(session: Optional[Session] = None) -> bool:
    return bool(effective_config(session)["api_key"])


def pricing(session: Optional[Session] = None) -> dict:
    """Precio por 1M de tokens (USD) y tasa de cambio USD->COP (settings)."""
    return {
        "price_per_1m_usd": appsettings.get_float("ai_price_per_1m_usd"),
        "usd_to_cop": appsettings.get_float("ai_usd_to_cop"),
    }


def cost_of(tokens: int, session: Optional[Session] = None) -> dict:
    """Costo estimado de un nº de tokens en USD y COP."""
    p = pricing(session)
    usd = (tokens / 1_000_000) * p["price_per_1m_usd"]
    cop = usd * p["usd_to_cop"]
    return {"usd": usd, "cop": cop}


# Proveedores soportados: solo los probados de punta a punta (chat, streaming,
# embeddings, carga del calendario y manejo de errores). Otro proveedor se agrega
# cuando se desarrolle y pruebe (aquí y en static/js/ai-provider.js).
PROVEEDORES = {
    "https://api.openai.com/v1": "OpenAI",
    "https://generativelanguage.googleapis.com/v1beta/openai/": "Gemini (Google)",
}


def provider_name(cfg: dict) -> str:
    """Nombre legible del proveedor según la base URL configurada."""
    base = (cfg.get("base_url") or "").strip().lower()
    if not base or "api.openai.com" in base:
        return "OpenAI"
    if "googleapis" in base:
        return "Gemini (Google)"
    return "No soportado"


def proveedor_valido(base_url: str) -> bool:
    """La URL base es la de un proveedor soportado (vacía = OpenAI)."""
    b = (base_url or "").strip()
    return not b or b in PROVEEDORES


def _get_client(session: Optional[Session] = None):
    cfg = effective_config(session)
    if not cfg["api_key"]:
        return None, cfg
    cache_key = (cfg["api_key"], cfg["base_url"])
    if cache_key not in _clients:
        from openai import OpenAI
        # base_url explícito siempre: si está vacío se usa el oficial de OpenAI.
        # (Importante: el SDK lee OPENAI_BASE_URL del entorno; una cadena vacía ahí
        #  produciría una URL sin protocolo. Pasarlo explícito lo evita.)
        base = (cfg["base_url"] or "").strip()
        # Blindaje: por defecto el SDK espera hasta 10 min y reintenta 2 veces; si
        # el proveedor se cuelga (p. ej. Gemini saturado, 503/timeouts), una pregunta
        # ocuparía el servidor hasta media hora. Con este límite falla a tiempo, el
        # usuario recibe un mensaje claro y se avisa en la campana (reportar_falla).
        # Segundos como número: no depende de la librería HTTP interna del SDK
        # (httpx hasta la 2.x, httpx2 desde la 3.x).
        _clients[cache_key] = OpenAI(
            api_key=cfg["api_key"],
            base_url=base or "https://api.openai.com/v1",
            timeout=float(IA_TIMEOUT_S),
            max_retries=IA_REINTENTOS,
        )
    return _clients[cache_key], cfg


def reset_client() -> None:
    _clients.clear()


def _client_and_release(session: Optional[Session]):
    """Lee la configuración del proveedor y SUELTA la conexión a la base antes de
    llamar a la IA (las respuestas pueden tardar segundos o minutos)."""
    client, cfg = _get_client(session)
    if session is not None:
        release(session)
    return client, cfg


# --------------------------------------------------------------------------- #
# Registro de consumo
# --------------------------------------------------------------------------- #
def _record_usage(session: Session, user_id: Optional[int], feature: str, model: str, usage) -> None:
    if usage is None:
        return
    session.add(AIUsage(
        user_id=user_id, feature=feature, model=model,
        prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
        completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
        total_tokens=getattr(usage, "total_tokens", 0) or 0,
    ))
    session.commit()
    _revisar_umbrales(session, user_id, getattr(usage, "total_tokens", 0) or 0)


def _revisar_umbrales(session: Session, user_id: Optional[int], nuevos: int) -> None:
    """Avisa en la campana cuando este consumo hace CRUZAR la alerta de gasto o
    el tope de tokens del usuario (solo al cruzar, no en cada mensaje)."""
    if not user_id or nuevos <= 0:
        return
    from ..models import User
    from .alertas import alertar
    total = month_token_total(session, user_id)
    antes = total - nuevos
    u = session.get(User, user_id)
    nombre = (u.full_name or u.email) if u else f"Usuario {user_id}"
    tope = tope_mensual()
    if tope > 0 and antes < tope <= total:
        from ..templating import miles as _miles
        alertar(session, "ia_tope", f"{nombre} usó {_miles(total)} tokens este mes (tope {_miles(tope)}). "
                "Ya no puede usar el asistente hasta el próximo mes o hasta subir el tope en "
                "Configuración → Inteligencia artificial.",
                titulo=f"{nombre} llegó a su tope mensual de tokens", horas=24 * 30)
    alerta_cop = appsettings.get_float("ai_monthly_cost_alert_cop")
    if alerta_cop > 0:
        c_antes, c_ahora = cost_of(antes)["cop"], cost_of(total)["cop"]
        if c_antes < alerta_cop <= c_ahora:
            from ..templating import cop as _cop
            pct = f", {round(total / tope * 100)} % de su tope" if tope > 0 else ""
            alertar(session, "ia_gasto", f"{nombre} lleva {_cop(c_ahora)} COP este mes (alerta en "
                    f"{_cop(alerta_cop)}{pct}). Sigue con IA hasta llegar a su tope.",
                    titulo=f"{nombre} superó la alerta de gasto de IA", horas=24 * 30)


_FALLAS = {
    # tipo: (título de la alerta, qué hacer, mensaje para el usuario)
    "cuota": ("IA sin saldo o sin cuota: el asistente no está respondiendo",
              "El proveedor rechazó la petición por saldo, cuota o límite de uso (429). Recarga saldo o "
              "sube el plan en la cuenta del proveedor, o cambia de proveedor en Configuración → Inteligencia artificial.",
              "El asistente no está disponible por ahora: se alcanzó el límite de uso del servicio de IA. "
              "Ya avisamos al administrador; inténtalo más tarde."),
    "llave": ("La llave de IA no es válida o no tiene permisos",
              "El proveedor rechazó la llave (401/403). Revísala en Configuración → Inteligencia artificial.",
              "El asistente no está disponible por ahora: hay un problema con la configuración de IA. "
              "Ya se avisó al administrador."),
    "saturado": ("El proveedor de IA está saturado o no responde a tiempo",
                 "El proveedor respondió 503 (alta demanda) o no contestó a tiempo. Suele ser temporal; si se "
                 "repite, considera otro modelo o un plan con facturación.",
                 "El servicio de IA está muy solicitado en este momento y no alcanzó a responder. "
                 "Inténtalo de nuevo en unos minutos."),
    "caida": ("El proveedor de IA no responde",
              "Error de conexión o del proveedor. Si se repite, revisa el estado del proveedor.",
              "El asistente no pudo responder en este momento. Inténtalo de nuevo en unos minutos."),
}


def tipo_falla(exc: Exception) -> str:
    """Clasifica un error del proveedor: cuota (saldo/límite), llave o caída."""
    estado = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    texto = f"{type(exc).__name__} {exc}".lower()
    if estado == 429 or any(k in texto for k in ("insufficient_quota", "quota", "resource_exhausted",
                                                  "billing", "credit", "rate limit", "ratelimit")):
        return "cuota"
    if estado in (401, 403) or any(k in texto for k in ("api key", "api_key", "unauthorized",
                                                         "permission", "authentication")):
        return "llave"
    if estado in (502, 503, 504) or any(k in texto for k in ("high demand", "overloaded", "unavailable",
                                                              "timeout", "timed out")):
        return "saturado"
    return "caida"


def reportar_falla(exc: Exception, origen: str, ref: str = "") -> str:
    """Avisa en la campana (una vez cada 6 h por tipo) que el proveedor de IA está
    fallando y devuelve el mensaje claro para el usuario. Nunca lanza excepción:
    el sistema sigue funcionando (el chat responde con el aviso, la base de
    conocimiento usa búsqueda por palabras)."""
    tipo = tipo_falla(exc)
    titulo, accion, mensaje = _FALLAS[tipo]
    try:
        from ..database import new_session
        from .alertas import alertar
        with new_session() as s:
            alertar(s, "ia_proveedor", f"{accion} Origen: {origen}. Detalle: {type(exc).__name__}: {str(exc)[:200]}",
                    titulo=titulo)
    except Exception:  # noqa: BLE001
        pass
    # Al usuario nunca se le muestra el error técnico del proveedor: solo el
    # mensaje claro y una referencia para buscar el detalle en Logs.
    return mensaje + (f" (Referencia: {ref})" if ref else "")


def _estimate_tokens(text: str) -> int:
    """Estimación aproximada de tokens (~4 caracteres por token)."""
    return max(1, round(len(text or "") / 4))


def _record_estimated(session: Session, user_id: Optional[int], feature: str, model: str,
                      prompt_text: str, completion_text: str) -> None:
    pt = _estimate_tokens(prompt_text)
    ct = _estimate_tokens(completion_text)
    session.add(AIUsage(
        user_id=user_id, feature=feature, model=model,
        prompt_tokens=pt, completion_tokens=ct, total_tokens=pt + ct,
    ))
    session.commit()
    _revisar_umbrales(session, user_id, pt + ct)


def month_token_total(session: Session, user_id: int) -> int:
    from ..models import now
    start = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = session.exec(
        select(AIUsage).where(AIUsage.user_id == user_id, AIUsage.created_at >= start)
    ).all()
    return sum(r.total_tokens for r in rows)


def tope_mensual() -> int:
    """Tope mensual de tokens, igual para cada usuario (Configuración → IA).
    0 = sin límite."""
    return appsettings.get_int("ai_monthly_token_limit")


def aviso_tope(session: Session, user, origen: str) -> str:
    """Usuario bloqueado por su tope mensual: avisa en la campana a quienes
    administran (una vez al mes por usuario, aunque el tope se haya bajado por
    debajo de lo ya consumido) y devuelve el mensaje claro para el usuario."""
    from datetime import date as _date
    from ..templating import miles
    from .alertas import alertar
    from ..models import today
    hoy = today()
    renueva = _date(hoy.year + (hoy.month == 12), hoy.month % 12 + 1, 1).strftime("%d/%m/%Y")
    tope, usado = tope_mensual(), month_token_total(session, user.id)
    nombre = user.full_name or user.email
    alertar(session, "ia_tope", f"{nombre} usó {miles(usado)} tokens este mes (tope {miles(tope)}) y ya no puede "
            f"usar la IA ({origen}) hasta el {renueva}, salvo que se suba el tope en Configuración → Inteligencia artificial.",
            titulo=f"{nombre} llegó a su tope mensual de tokens", horas=24 * 31)
    logs.info("ia.tope", "IA-005", f"Usuario {user.id} bloqueado por tope mensual ({usado}/{tope} tokens) en {origen}")
    return (f"Llegaste a tu tope mensual de IA ({miles(tope)} tokens). Se renueva el {renueva}. "
            "Si lo necesitas antes, un administrador puede subirlo en Configuración → Inteligencia artificial.")


def over_monthly_limit(session: Session, user_id: int) -> bool:
    limit = tope_mensual()
    if limit <= 0:
        return False
    return month_token_total(session, user_id) >= limit


# --------------------------------------------------------------------------- #
# Embeddings + RAG
# --------------------------------------------------------------------------- #
def _chunk_text(text: str, size: int = 900, overlap: int = 150) -> List[str]:
    text = re.sub(r"\s+\n", "\n", text).strip()
    if not text:
        return []
    chunks, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        chunks.append(text[start:end])
        start += size - overlap
    return chunks


# --------------------------------------------------------------------------- #
# Embeddings locales (fallback cuando el proveedor remoto falla o no está
# habilitado). Modelo multilingüe pequeño: calidad buena en español y bajo
# consumo (~120MB en disco, ~500MB en RAM). Se carga perezosamente la 1ª vez.
# --------------------------------------------------------------------------- #
_LOCAL_MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"
_LOCAL_DIM = 384          # dimensión de los vectores del modelo local
_local_model = None
# Tope de la consulta que se embebe (la pregunta del usuario, nunca el adjunto):
# el límite de OpenAI es 8.192 tokens y una consulta real cabe de sobra.
_QUERY_MAX_CHARS = 2000


def _get_local_embedder():
    global _local_model
    if _local_model is None:
        from sentence_transformers import SentenceTransformer
        _local_model = SentenceTransformer(_LOCAL_MODEL_NAME)
    return _local_model


def _embed_local(texts: List[str]) -> List[List[float]]:
    model = _get_local_embedder()
    vecs = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vecs]


def modelo_embeddings_actual() -> str:
    """Modelo con el que hoy se calculan las huellas (el configurado)."""
    return appsettings.get("ai_embedding_model") if ai_enabled() else ""


def _embed(session: Optional[Session], texts: List[str],
           allow_local: bool = True, modelo: Optional[list] = None) -> Optional[List[List[float]]]:
    """Devuelve los embeddings de `texts`. Intenta primero con el proveedor remoto
    (OpenAI/compatibles); si falla o no está configurado, usa el modelo LOCAL solo
    si `allow_local` y el ambiente es de desarrollo: cargarlo cuesta ~700 MB de
    RAM (H2, OOMKilled en QA), así que en QA/PRO nunca se carga; si el proveedor
    remoto falla, se devuelve None y el asistente usa búsqueda léxica.
    Suelta la conexión a la base antes de calcular (red o CPU)."""
    allow_local = allow_local and appsettings.is_dev()
    client, cfg = _client_and_release(session)
    if client is not None:
        try:
            resp = client.embeddings.create(model=cfg["embedding_model"], input=texts)
            if modelo is not None:
                modelo.append(cfg["embedding_model"])
            return [d.embedding for d in resp.data]
        except Exception as exc:
            logs.warn("ia.embeddings", "IA-002",
                      f"Proveedor remoto falló ({type(exc).__name__}: {str(exc)[:200]}); "
                      + ("se usa el modelo local." if allow_local else "búsqueda por palabras."))
            reportar_falla(exc, "búsqueda en la base de conocimiento (embeddings)")
    if not allow_local:
        return None
    # Fallback local (gratis, sin red)
    try:
        vectores = _embed_local(texts)
        if modelo is not None:
            modelo.append("local:" + _LOCAL_MODEL_NAME)
        return vectores
    except Exception as exc:
        logs.error("ia.embeddings", "IA-003", f"Modelo local también falló: {type(exc).__name__}: {exc}")
        return None


def _kb_dim(session: Session, exclude_doc: Optional[int] = None) -> Optional[int]:
    """Dimensión de los vectores ya guardados en la base de conocimiento (None si
    no hay ninguno). Lee un solo fragmento."""
    q = (select(KBChunk.embedding).join(KBDocument, KBDocument.id == KBChunk.document_id)
         .where(KBChunk.embedding != "", KBDocument.deleted_at == None))  # noqa: E711
    if exclude_doc is not None:
        q = q.where(KBChunk.document_id != exclude_doc)
    emb = session.exec(q.limit(1)).first()
    try:
        return len(json.loads(emb)) if emb else None
    except Exception:  # noqa: BLE001
        return None


def index_document(session: Session, doc: KBDocument, text: str, user_id: Optional[int] = None) -> int:
    # El modelo local solo se usa si la base ya está indexada con él (o está
    # vacía): así no se mezclan vectores de dimensiones distintas ni se carga
    # el modelo en memoria cuando la base es de OpenAI. Además, _embed nunca lo
    # carga fuera de desarrollo: en QA/PRO, si OpenAI falla, el documento queda
    # sin vectores (búsqueda léxica, etiqueta "Sin embeddings" en Admin).
    kb_dim = _kb_dim(session, exclude_doc=doc.id)
    allow_local = kb_dim in (None, _LOCAL_DIM)
    for old in session.exec(select(KBChunk).where(KBChunk.document_id == doc.id)).all():
        session.delete(old)
    session.commit()

    chunks = _chunk_text(text)
    vectors = None
    usado: list = []
    if chunks:
        vectors = _embed(session, chunks, allow_local=allow_local, modelo=usado)
    if chunks and not vectors:
        logs.warn("kb.indexar", "KB-001",
                  f"Documento {doc.id} ({doc.title}) indexado sin embeddings: {len(chunks)} fragmento(s)")
        from .alertas import alertar
        alertar(session, "kb_sin_embeddings", f"“{doc.title}” quedó con búsqueda solo por palabras: la IA no respondió. "
                "Usa Reindexar en Base de conocimiento cuando esté disponible.",
                titulo=f"“{doc.title[:80]}” quedó sin búsqueda completa", horas=24)
    for i, content in enumerate(chunks):
        emb = json.dumps(vectors[i]) if vectors else ""
        session.add(KBChunk(document_id=doc.id, ordinal=i, content=content, embedding=emb,
                            embedding_model=(usado[0][:120] if vectors and usado else None)))
    from ..models import now
    doc.updated_at = now()          # marca el cambio de la base: reinicia las conversaciones
    session.add(doc)
    session.commit()
    return len(chunks)


def ultimo_cambio_kb(session: Session):
    """Fecha del último cambio de la base de conocimiento: documento cargado,
    reindexado, restaurado (updated_at) o eliminado (deleted_at)."""
    from sqlalchemy import func
    cargado = session.exec(select(func.max(KBDocument.updated_at))).one()
    borrado = session.exec(select(func.max(KBDocument.deleted_at))).one()
    fechas = [f for f in (cargado, borrado) if f]
    return max(fechas) if fechas else None


def reiniciar_si_cambio_kb(session: Session, user_id: int) -> bool:
    """Si la conversación del usuario empezó antes del último cambio de la base de
    conocimiento, se borra: así responde solo con la información vigente
    (acuerdo con el cliente, 26/11/2026). Devuelve True si la reinició."""
    from sqlalchemy import func
    from ..models import ChatMessage
    cambio = ultimo_cambio_kb(session)
    if not cambio:
        return False
    inicio = session.exec(select(func.min(ChatMessage.created_at)).where(ChatMessage.user_id == user_id)).one()
    if not inicio or inicio >= cambio:
        return False
    for m in session.exec(select(ChatMessage).where(ChatMessage.user_id == user_id)).all():
        session.delete(m)
    session.commit()
    return True


def _cosine(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# Palabras vacías en español (se excluyen de la búsqueda léxica para no sumar ruido).
_STOPWORDS = {
    "de", "la", "el", "en", "y", "a", "que", "los", "las", "un", "una", "por", "con",
    "para", "del", "al", "se", "su", "sus", "es", "lo", "como", "mas", "más", "o", "u",
    "e", "si", "no", "ya", "me", "mi", "te", "le", "les", "son", "the", "of", "to",
    "qué", "cual", "cuál", "cuales", "cuáles", "donde", "dónde", "cuando", "cuándo",
}
# Palabras de "acción/petición" que no identifican el tema (traen ruido en la búsqueda).
_ACTION_WORDS = {
    "dame", "dime", "muestra", "muestrame", "muéstrame", "explica", "explicame",
    "explícame", "haz", "hazme", "genera", "quiero", "necesito", "puedes", "puede",
    "podrias", "podrías", "ayudame", "ayúdame", "ayuda", "resumen", "resume",
    "resumeme", "resúmeme", "lista", "listame", "listado", "detalle", "detalla",
    "cual", "cuál", "cuales", "cuáles", "donde", "dónde", "cuando", "cuándo",
    "informacion", "información", "info", "sobre", "acerca", "contenido",
    "documento", "doc", "archivo", "pdf", "word", "por", "favor", "porfa",
    "hola", "buenos", "buenas", "dias", "días", "tardes", "noches",
}


def retrieve_with_sources(session: Session, query: str, k: int = 5) -> Tuple[List[str], List[str]]:
    """Devuelve (fragmentos, títulos_de_documento) más relevantes para `query`.

    `query` es la PREGUNTA del usuario (nunca el texto de un adjunto, H2)."""
    query = (query or "").strip()[:_QUERY_MAX_CHARS]
    if not query:
        return [], []
    # Todo lo que se necesita de la base se carga aquí, en memoria (fragmentos y
    # títulos); _embed suelta la conexión antes de calcular el vector de la consulta.
    chunks = [(c.content, c.embedding, c.document_id, c.ordinal)
              for c in session.exec(select(KBChunk).join(KBDocument, KBDocument.id == KBChunk.document_id)
                                    .where(KBDocument.deleted_at == None)).all()]  # noqa: E711 (sin eliminados)
    if not chunks:
        return [], []
    doc_title = {d.id: (d.title or "") for d in session.exec(documentos_vigentes()).all()}

    # Solo vale la pena embeber la consulta si HAY fragmentos con embedding.
    # Si no, vamos directo a búsqueda léxica y ahorramos una llamada (más rápido).
    # El modelo local solo se carga si la base está indexada con él: un vector
    # local (384) no sirve contra vectores de OpenAI (1536) y cargarlo tumba el pod.
    first_emb = next((c[1] for c in chunks if c[1]), "")
    qvec = None
    if first_emb:
        try:
            kb_dim = len(json.loads(first_emb))
        except Exception:  # noqa: BLE001
            kb_dim = None
        try:
            qv = _embed(session, [query], allow_local=(kb_dim == _LOCAL_DIM))
            qvec = qv[0] if qv else None
        except Exception:
            qvec = None

    scored: List[Tuple[float, tuple]] = []
    if qvec is not None:
        qdim = len(qvec)
        for c in chunks:
            if not c[1]:
                continue
            try:
                v = json.loads(c[1])
                if len(v) != qdim:
                    continue  # vector viejo de otra dimension: ignorarlo (hay que reindexar)
                scored.append((_cosine(qvec, v), c))
            except Exception:
                pass
    if not scored:
        # Búsqueda léxica (fallback cuando no hay embeddings). Se mejora para que
        # consultas tipo "resume definiciones y roles" o "resume el documento de
        # roles" encuentren los documentos relevantes aunque no haya embeddings.
        # - Términos de 2+ caracteres (acrónimos como IEP, APP, OI, DOT, VMO).
        # - Se filtran stopwords Y palabras de "acción" (resume, dame, lista…) que
        #   no identifican tema y por eso traen ruido.
        # - Se puntúa también el título del documento (fuerte): si la consulta
        #   coincide con el nombre del documento, debe ir primero.
        terms = {t for t in re.findall(r"\w+", query.lower())
                 if len(t) >= 2 and t not in _STOPWORDS and t not in _ACTION_WORDS}
        for c in chunks:
            low = c[0].lower()
            score = float(sum(low.count(t) for t in terms))
            # Bonus por coincidencia con el título del documento (peso alto)
            title_low = doc_title.get(c[2], "").lower()
            if title_low:
                title_hits = sum(1 for t in terms if t in title_low)
                score += title_hits * 5.0  # cada término en el título pesa 5x
            scored.append((score, c))

    scored.sort(key=lambda x: x[0], reverse=True)
    return _armar_contexto(chunks, scored, doc_title, k)


def _completo(partes: List[tuple]) -> str:
    """Texto completo de un documento a partir de sus fragmentos en orden
    (cada fragmento repite los últimos 150 caracteres del anterior)."""
    partes = sorted(partes, key=lambda c: c[3])
    return "".join(p[0] if i == 0 else p[0][150:] for i, p in enumerate(partes))


def _armar_contexto(chunks, scored, doc_title, k) -> Tuple[List[str], List[str]]:
    """Arma el contexto POR DOCUMENTO (acuerdo con el cliente, 26/11/2026: el
    asistente debe tener en cuenta todos los archivos de la base):
    - Documentos relevantes: los de los `k` mejores fragmentos y además cualquier
      documento cuyo mejor fragmento esté cerca del mejor resultado (así un tema
      repartido en varios archivos trae todos).
    - Documento corto (hasta _DOC_COMPLETO_CHARS, p. ej. los prompts de HU,
      señales o acta): va COMPLETO. Documento largo: sus fragmentos relevantes.
    - Tope total _RAG_MAX_CHARS para no disparar el consumo de tokens."""
    validos = [(sc, c) for sc, c in scored if sc > 0]
    if not validos:
        return [], []
    mejor = validos[0][0]
    elegidos = [c for _, c in validos[:k]]
    mejor_por_doc = {}
    for sc, c in validos:
        mejor_por_doc.setdefault(c[2], (sc, c))
    for sc, c in mejor_por_doc.values():
        if sc >= mejor * _RAG_CERCANIA and c not in elegidos:
            elegidos.append(c)
    orden_docs = []
    for c in elegidos:
        if c[2] not in orden_docs:
            orden_docs.append(c[2])
    por_doc = {}
    for c in chunks:
        por_doc.setdefault(c[2], []).append(c)

    contents, titles, usado = [], [], 0
    for did in orden_docs:
        title = doc_title.get(did) or "KB"
        completo = _completo(por_doc.get(did, []))
        if len(completo) <= _DOC_COMPLETO_CHARS:
            cuerpo = completo
        else:
            cuerpo = "\n[…]\n".join(c[0] for c in sorted((c for c in elegidos if c[2] == did), key=lambda c: c[3]))
        bloque = f"[Documento: {title}]\n{cuerpo}"
        if usado + len(bloque) > _RAG_MAX_CHARS:
            resto = _RAG_MAX_CHARS - usado
            if resto < 400:
                break
            bloque = bloque[:resto] + "\n[…]"
        contents.append(bloque)
        usado += len(bloque)
        if title not in titles:
            titles.append(title)
    return contents, titles


def retrieve(session: Session, query: str, k: int = 5) -> List[str]:
    return retrieve_with_sources(session, query, k)[0]


# Contexto recuperado de la base de conocimiento por consulta.
_RAG_K = 8                 # mejores fragmentos que definen los documentos relevantes
_RAG_CERCANIA = 0.8       # otro documento entra si su mejor fragmento puntúa >= 80 % del mejor
_DOC_COMPLETO_CHARS = 6000  # documento corto (~3 páginas): va completo
_RAG_MAX_CHARS = 16000    # tope del contexto (~4.000 tokens por pregunta)
_HISTORY_TURNS = 4    # nº de mensajes previos de contexto


def _build_messages(session, question, history, system_prompt, search_query=None):
    # La búsqueda en la base de conocimiento usa solo la consulta del usuario
    # (`search_query`); `question` puede traer además el texto de un adjunto.
    query = question if search_query is None else search_query
    contents, titles = retrieve_with_sources(session, query, k=_RAG_K)
    trimmed = contents                     # ya vienen por documento y dentro del tope
    sys = (system_prompt or appsettings.get("chat_system_prompt"))
    if trimmed:
        sys += (
            "\n\nCONTEXTO (documentos de la base de conocimiento: completos si son cortos, "
            "o sus partes relevantes):\n"
            + "\n\n---\n\n".join(trimmed) +
            "\n\nINSTRUCCIONES OBLIGATORIAS:\n"
            "- El CONTEXTO anterior ES la base de conocimiento disponible AHORA para esta "
            "consulta. Son fragmentos reales del/los documento(s) que el usuario tiene cargado(s).\n"
            "- Si el usuario pide 'resume', 'resumen', 'lista', 'explica', 'detalla', 'cuéntame', "
            "'dame información', etc. de un tema o documento, constrúyelo con el CONTEXTO "
            "(aunque no esté el documento completo: resume lo que tengas). "
            "NO respondas 'No está en la base de conocimiento' si el CONTEXTO trae fragmentos "
            "del tema o del documento que el usuario nombra.\n"
            "- 'resume el documento de X' = 'resume lo que diga la base de conocimiento sobre X' "
            "usando lo que haya en el CONTEXTO. No necesitas el documento completo para resumir.\n"
            "- Solo responde 'No está en la base de conocimiento' cuando el CONTEXTO esté "
            "VACÍO o cuando sus fragmentos NO tengan ninguna relación con la pregunta.\n"
            "- Si el CONTEXTO incluye enlaces o URLs relevantes, inclúyelos en la respuesta."
        )
    messages = [{"role": "system", "content": sys}]
    for m in (history or [])[-_HISTORY_TURNS:]:
        messages.append({"role": m["role"], "content": m["content"]})

    # Si la pregunta es un resumen/listado genérico ("resume el documento"), añadimos
    # un nudge para que el modelo use el CONTEXTO en vez de rechazar.
    q_low = (question or "").lower()
    nudge_words = ("resume", "resumen", "lista", "listado", "explica", "detalla",
                   "cuéntame", "cuentame", "dame", "información", "informacion",
                   "contenido", "contexto", "general", "sobre")
    doc_words = ("documento", "doc", "pdf", "word", "archivo", "contenido", "base de conocimiento",
                 "base de conocimientos", "roles", "definiciones", "procedimiento", "procedimientos")
    looks_like_summary = (any(w in q_low for w in nudge_words) and
                          any(w in q_low for w in doc_words)) and trimmed
    if looks_like_summary:
        question = (question + "\n\n[Usa los fragmentos del CONTEXTO para armar la respuesta. "
                    "No digas que no está en la base de conocimiento: resume/lista lo que esté en el CONTEXTO.]")
    messages.append({"role": "user", "content": question})
    return messages, contents, titles


_FALLBACK = (
    "El asistente de IA no está configurado (falta la API key del proveedor). "
    "Un administrador puede configurarlo en Configuración → Inteligencia artificial."
)


def answer(session: Session, user_id: Optional[int], question: str,
           history: Optional[list] = None, system_prompt: Optional[str] = None,
           feature: str = "chat") -> Tuple[str, List[str]]:
    """Respuesta completa. Devuelve (texto, fuentes)."""
    client, cfg = _get_client(session)
    messages, contents, titles = _build_messages(session, question, history, system_prompt)
    release(session)  # sin conexión retenida mientras responde la IA

    if client is None:
        if contents:
            return ("No hay proveedor de IA configurado, pero esto es lo más relevante "
                    "de la base de conocimiento:\n\n" + contents[0][:1500]), titles
        return _FALLBACK, []

    resp = client.chat.completions.create(model=cfg["model"], messages=messages,
                                          temperature=0.2, max_tokens=MAX_TOKENS_RESPUESTA)
    _record_usage(session, user_id, feature, cfg["model"], getattr(resp, "usage", None))
    texto = resp.choices[0].message.content or ""
    if getattr(resp.choices[0], "finish_reason", None) == "length":
        logs.warn("ia.chat", "IA-004", f"Usuario {user_id}: respuesta cortada por longitud ({feature})")
        texto += AVISO_CORTE
    return texto, titles


# Cupo de salida por respuesta. Los modelos que "razonan" (p. ej. Gemini 2.5/3
# Flash) gastan parte de este cupo pensando antes de escribir: con 1.200 la
# respuesta visible se cortaba a la mitad. El tope mensual por usuario sigue
# limitando el gasto total.
MAX_TOKENS_RESPUESTA = 4096
AVISO_CORTE = ("\n\n⚠️ La respuesta se cortó por longitud. Escribe «continúa» para seguir, "
               "o pide algo más puntual.")


def answer_stream(session: Session, user_id: Optional[int], question: str,
                  history: Optional[list] = None, system_prompt: Optional[str] = None,
                  search_query: Optional[str] = None):
    """Generador que produce (chunk_texto). El último yield es un dict de metadatos
    con las fuentes. Funciona con y sin proveedor (fallback en trozos)."""
    client, cfg = _get_client(session)
    messages, contents, titles = _build_messages(session, question, history, system_prompt,
                                                 search_query=search_query)
    release(session)  # sin conexión retenida mientras la IA escribe (puede tardar minutos)

    if client is None:
        text = ("No hay proveedor de IA configurado, pero esto es lo más relevante de la "
                "base de conocimiento:\n\n" + contents[0][:1500]) if contents else _FALLBACK
        for word in text.split(" "):
            yield word + " "
        yield {"sources": titles, "text": text}
        return

    # Pide que el stream incluya el uso de tokens al final (compatible con OpenAI/Gemini).
    try:
        stream = client.chat.completions.create(
            model=cfg["model"], messages=messages, temperature=0.2, max_tokens=MAX_TOKENS_RESPUESTA,
            stream=True, stream_options={"include_usage": True})
    except TypeError:
        stream = client.chat.completions.create(
            model=cfg["model"], messages=messages, temperature=0.2, max_tokens=MAX_TOKENS_RESPUESTA, stream=True)

    full = []
    usage = None
    cortada = False
    for part in stream:
        if getattr(part, "usage", None):
            usage = part.usage
        delta = None
        if part.choices:
            if getattr(part.choices[0], "finish_reason", None) == "length":
                cortada = True
            if part.choices[0].delta:
                delta = part.choices[0].delta.content
        if delta:
            full.append(delta)
            yield delta
    if cortada:
        logs.warn("ia.chat", "IA-004", f"Usuario {user_id}: respuesta cortada por longitud")
        full.append(AVISO_CORTE)
        yield AVISO_CORTE
    text = "".join(full)

    # Registro de consumo: real si el stream lo trae; si no, estimado por longitud.
    if usage is not None:
        _record_usage(session, user_id, "chat", cfg["model"], usage)
    else:
        prompt_text = "\n".join(m.get("content", "") for m in messages)
        _record_estimated(session, user_id, "chat", cfg["model"], prompt_text, text)
    yield {"sources": titles, "text": text}


# Reglas del asistente: settings (Configuración → Límites de uso); la pantalla
# aplica las mismas (static/js/app.js lee los valores de la plantilla).
def reglas_mensaje() -> dict:
    return {"max_pregunta": appsettings.get_int("asistente_max_caracteres"),
            "riesgo_min": appsettings.get_int("riesgo_min_palabras"),
            "riesgo_max": appsettings.get_int("riesgo_max_caracteres")}


def validar_mensaje(texto: str, modo: str, con_adjunto: bool) -> str:
    """Motivo por el que el mensaje no se procesa ("" si es válido). Se revisa
    ANTES de llamar a la IA: un mensaje inválido no gasta tokens."""
    texto = (texto or "").strip()
    r = reglas_mensaje()
    MAX_PREGUNTA, RIESGO_MIN_PALABRAS, RIESGO_MAX = r["max_pregunta"], r["riesgo_min"], r["riesgo_max"]
    if len(texto) > MAX_PREGUNTA:
        return (f"Tu mensaje tiene {len(texto):,} caracteres y el máximo es {MAX_PREGUNTA:,}. ".replace(",", ".")
                + "Para textos largos, adjúntalo como documento y pregunta sobre él.")
    if modo != "risk":
        return ""
    if con_adjunto:
        return "Mejorar riesgo trabaja con el texto escrito: quita el adjunto o usa Enviar para consultar el documento."
    if len(re.findall(r"[^\W\d_]{2,}", texto)) < RIESGO_MIN_PALABRAS:
        return f"Escribe el riesgo en al menos {RIESGO_MIN_PALABRAS} palabras (por ejemplo: «retraso en la entrega de documentos»)."
    if texto.endswith("?"):
        return "Eso parece una pregunta: usa Enviar. Mejorar riesgo reescribe un riesgo que ya identificaste."
    if len(texto) > RIESGO_MAX:
        return (f"El riesgo tiene {len(texto):,} caracteres y el máximo es {RIESGO_MAX:,}. ".replace(",", ".")
                + "Escribe un riesgo a la vez, o adjunta el documento y usa Enviar.")
    return ""


def improve_risk(session: Session, user_id: Optional[int], risk_text: str) -> Tuple[str, List[str]]:
    prompt = (
        "Mejora la redacción del siguiente riesgo para alinearlo con el estándar de XM "
        "(enunciado causa-evento-consecuencia, con responsable, fecha y causa raíz).\n"
        "Devuelve SIEMPRE esta estructura en Markdown:\n\n"
        "### Riesgo corregido\n"
        "Debido a [causa], puede ocurrir [evento incierto], lo que llevaría a [consecuencia].\n\n"
        "### Detalle\n"
        "- **Responsable:** ...\n"
        "- **Fecha de identificación:** ...\n"
        "- **Causa raíz:** ...\n\n"
        "### Qué faltaba\n"
        "- (lista breve de lo que se ajustó o faltaba)\n\n"
        "Si algún dato no está en el texto, escribe 'No especificado'; no lo inventes.\n\n"
        "RIESGO:\n" + risk_text
    )
    return answer(session, user_id, prompt, feature="risk")


# --------------------------------------------------------------------------- #
# Carga de eventos de calendario a partir de lenguaje natural (prompt)
# --------------------------------------------------------------------------- #
def _close_open_structures(fragment: str) -> List[str]:
    """Cierra llaves/corchetes abiertos en un JSON truncado, ignorando los que
    están dentro de strings. Devuelve variantes (con y sin coma final colgante)."""
    stack: List[str] = []
    in_string = False
    escape = False
    for ch in fragment:
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if stack and ((ch == "}" and stack[-1] == "{") or (ch == "]" and stack[-1] == "[")):
                stack.pop()
    suffix = "".join("}" if o == "{" else "]" for o in reversed(stack))
    base = fragment.rstrip()
    variants = [base + suffix]
    if base.endswith(","):
        variants.insert(0, base[:-1] + suffix)
    return variants


def _decode_json(text: str):
    """Decodifica `text` como JSON tolerando markdown ```json```, texto alrededor
    y truncamientos. Devuelve el objeto o None."""
    text = (text or "").strip()
    if not text:
        return None

    # 1) Bloque de código markdown ```json ... ```
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        text = m.group(1).strip()

    # 2) Intento directo sobre todo el texto.
    try:
        return json.loads(text)
    except Exception:
        pass

    # 3) raw_decode desde el primer carácter estructural ('{' o '['): ignora
    #    texto previo y posterior. Se usa solo el índice mínimo para no confundir
    #    un array truncado con su primer objeto interno.
    starts = {text.find("{"), text.find("[")}
    starts.discard(-1)
    if starts:
        idx = min(starts)
        try:
            obj, _ = json.JSONDecoder().raw_decode(text[idx:])
            return obj
        except Exception:
            pass

        # 4) Reparación de truncamiento: cierra estructuras abiertas.
        fragment = text[idx:]
        for candidate in _close_open_structures(fragment):
            try:
                return json.loads(candidate)
            except Exception:
                continue

    return None


def _parse_json_events(content: str) -> Optional[List[dict]]:
    """Extrae y valida una lista de eventos desde la salida JSON del modelo.

    Tolera bloques de código markdown ```json```, texto alrededor del JSON y, si
    el JSON se trunca (respuestas muy largas), intenta recuperar los eventos
    completos que sí alcanzó a generar. Devuelve una lista de dicts normalizados
    o None si no hay nada parseable."""
    data = _decode_json(content)
    if data is None:
        return None
    events = data.get("events") if isinstance(data, dict) else data
    if not isinstance(events, list):
        return None
    result: List[dict] = []
    for e in events:
        if not isinstance(e, dict):
            continue
        title = str(e.get("title", "")).strip()
        if not title:
            continue
        result.append({
            "event_date": str(e.get("event_date", "")).strip(),
            "event_time": str(e.get("event_time", "")).strip(),
            "category": str(e.get("category", "recordatorio")).strip().lower(),
            "title": title,
            "description": str(e.get("description", "")).strip(),
        })
    return result


def _create_json(client, model, messages, max_tokens: int):
    """Crea una respuesta pidiendo JSON. Usa el modo JSON del proveedor si lo
    soporta (response_format); si el proveedor no lo acepta, reintenta sin él.
    Reduce el JSON malformado y ahorra tokens frente a dejarlo libre."""
    try:
        return client.chat.completions.create(
            model=model, messages=messages, temperature=0.0,
            max_tokens=max_tokens, response_format={"type": "json_object"})
    except Exception:
        return client.chat.completions.create(
            model=model, messages=messages, temperature=0.0, max_tokens=max_tokens)


def parse_calendar_events(session: Session, user_id: Optional[int], prompt: str
                          ) -> Tuple[List[dict], str]:
    """Interpreta un prompt en lenguaje natural y devuelve los eventos detectados.

    Devuelve (eventos, error). Si hay error, `eventos` viene vacío."""
    client, cfg = _client_and_release(session)
    if client is None:
        return [], "No hay proveedor de IA configurado."

    system = (
        "Eres un asistente que convierte texto en eventos de calendario. "
        "Devuelve ÚNICAMENTE un JSON válido (sin markdown) con esta estructura: "
        '{"events":[{"event_date":"YYYY-MM-DD","event_time":"HH:MM","category":"diaria|semanal|mensual|cierre|recordatorio|matricula",'
        '"title":"...","description":"..."}]}. '
        f"Hoy es {date.today().isoformat()}. "
        "Interpreta fechas relativas ('el lunes', 'el 15 de marzo', 'el próximo viernes', "
        "'la próxima semana', 'cada semana de este mes', etc.) como fechas concretas. "
        "Si una fecha no es clara, usa la de hoy. "
        "La hora (event_time) en formato HH:MM de 24 horas. NUNCA dejes event_time vacío: "
        "extrae SIEMPRE la hora cuando el texto la mencione, convirtiéndola a 24 horas; "
        "ej. 'a las 2 de la tarde' -> '14:00', '9am' -> '09:00', 'a las 2:00 p.m.' -> '14:00', "
        "'a las 15:00' -> '15:00'. Si el texto NO menciona ninguna hora, usa '08:00' por defecto. "
        "Nunca pongas la hora dentro de event_date. "
        "Clasifica la categoría según el tipo de evento; si dudas, usa 'recordatorio'. "
        "No inventes eventos que no aparezcan en el texto. "
        "El título debe ser breve y claro; la descripción puede detallar más."
    )
    try:
        resp = _create_json(client, cfg["model"], [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ], max_tokens=8000)
        _record_usage(session, user_id, "calendar_ia", cfg["model"], getattr(resp, "usage", None))
        content = resp.choices[0].message.content
    except Exception as exc:  # noqa: BLE001
        ref = logs.error("ia.calendario", "IA-001", f"Usuario {user_id}, carga de eventos: {type(exc).__name__}: {str(exc)[:300]}")
        return [], reportar_falla(exc, "carga de eventos con IA", ref)

    events = _parse_json_events(content)
    if events is None:
        # Un reintento mejora la fiabilidad ante respuestas malformadas puntuales.
        try:
            resp = _create_json(client, cfg["model"], [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
                {"role": "assistant", "content": content},
                {"role": "user", "content": (
                    "Tu respuesta anterior no era un JSON válido. Devuélvela de nuevo "
                    "únicamente como JSON, sin markdown ni texto adicional, con la "
                    "estructura exacta solicitada."
                )},
            ], max_tokens=8000)
            _record_usage(session, user_id, "calendar_ia", cfg["model"], getattr(resp, "usage", None))
            content = resp.choices[0].message.content
            events = _parse_json_events(content)
        except Exception:
            events = None
    if events is None:
        snippet = (content or "").strip().replace("\n", " ")
        if len(snippet) > 400:
            snippet = snippet[:400] + "..."
        return [], f"La IA no devolvió un JSON válido de eventos. Respuesta: {snippet}"
    return events, ""
