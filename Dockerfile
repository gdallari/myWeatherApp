# One image for the whole app: the API and the built frontend, served by the same process.
# Built once per commit of main (.github/workflows/deliver.yml) and never rebuilt: staging and
# production run the very same image. Base images are updated by Dependabot (docker ecosystem).
ARG NODE_VERSION=22
ARG PYTHON_VERSION=3.12

# --- frontend: static files -----------------------------------------------------------------
FROM node:${NODE_VERSION}-slim AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run -s build

# --- backend: virtualenv with the locked runtime dependencies only ----------------------------
FROM python:${PYTHON_VERSION}-slim AS backend
RUN pip install --no-cache-dir uv==0.13.6
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# --- runtime ----------------------------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim
# What the image was built from: answered by GET /api/version, checked after every deploy.
ARG APP_VERSION=dev
ARG APP_COMMIT=unknown
# /data holds the database: the only folder the app writes. Mount a volume there, or the data
# end with the container.
RUN useradd --system --uid 10001 --no-create-home app \
    && mkdir /data && chown 10001:10001 /data
WORKDIR /app
COPY --from=backend /app/.venv ./.venv
COPY backend/app ./app
COPY --from=frontend /src/dist ./static
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    STATIC_DIR=/app/static \
    PORT=8000 \
    APP_DB_PATH=/data/app.db \
    APP_VERSION=${APP_VERSION} \
    APP_COMMIT=${APP_COMMIT}
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ['PORT'] + '/api/health', timeout=2)"]
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"$PORT\""]
