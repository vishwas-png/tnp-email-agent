# 1. Build the website
FROM node:22-slim AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# Public by design: browsers need it to subscribe to notifications.
ARG VITE_VAPID_PUBLIC_KEY
RUN test -n "$VITE_VAPID_PUBLIC_KEY" || (echo "VITE_VAPID_PUBLIC_KEY is missing" && exit 1)
RUN VITE_VAPID_PUBLIC_KEY="$VITE_VAPID_PUBLIC_KEY" npm run build

# 2. The API, which also serves the website
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 EMBEDDING_CACHE_DIR=/app/models MALLOC_ARENA_MAX=2
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ backend/
# Download the search model now, so a sleeping server does not fetch it on every wake-up.
RUN python -c "from backend.rag.embedder import embed_query; embed_query('warm up')"
ENV HF_HUB_OFFLINE=1
COPY --from=web /app/frontend/dist frontend/dist
RUN useradd --system app
USER app
# The host chooses the port. One worker: each would load its own copy of the model.
CMD ["sh", "-c", "exec uvicorn backend.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
