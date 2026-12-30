FROM node:22-alpine AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /srv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
COPY api/pyproject.toml api/uv.lock ./
RUN uv sync --frozen --no-dev --no-cache
COPY api/app app
COPY --from=web /web/dist static
RUN useradd --system app
USER app
EXPOSE 8010
CMD ["sh", "-c", "exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port ${PORT:-8010} --no-proxy-headers --timeout-graceful-shutdown 5"]
