# syntax=docker/dockerfile:1

# ---------- Etapa de build: instala dependencias en un venv aislado ----------
FROM python:3.12-slim AS builder
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

# build-essential solo por si alguna dependencia no trae wheel; no queda en la imagen final.
RUN apt-get update && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Pre-descarga el modelo de embeddings local a /opt/models para que el primer
# arranque del contenedor NO se quede esperando esa descarga (~120 MB).
ENV HF_HOME=/opt/models
RUN python -c "from sentence_transformers import SentenceTransformer; \
    SentenceTransformer('paraphrase-multilingual-MiniLM-L12-v2')"

# ---------- Etapa final: imagen ligera de ejecución ----------
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    HF_HOME=/opt/models
WORKDIR /app

# Usuario sin privilegios (buena práctica de seguridad en producción).
RUN useradd -m -u 1000 appuser

# Venv, modelo de embeddings pre-descargado y código de la app.
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/models /opt/models
COPY app ./app

# Carpeta de datos (uploads / persistencia) con permisos del usuario de la app.
# También el cache del modelo de embeddings (lo deja escribir si descarga alguno).
RUN mkdir -p /app/data/uploads && chown -R appuser:appuser /app /opt/models
USER appuser

EXPOSE 8000

# La app expone /health; Docker lo usa para saber si el contenedor está sano.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health').status==200 else 1)"

# Un solo proceso: el planificador (APScheduler) corre en el proceso; con varios
# workers se duplicarían los envíos programados. Para escalar horizontalmente,
# usar un scheduler externo y aumentar --workers.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
