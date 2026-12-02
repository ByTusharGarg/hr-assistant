# Production image for HR Assistant FastAPI backend.
# Supports both HTTP MCP (HORILLA_MCP_URL) and pgvector RAG out of the box.
FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HANDBOOK_PATH=/app/data/handbook.md

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src
COPY data/handbook.md ./data/handbook.md

RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 app \
    && chown -R app:app /app

USER app

EXPOSE 8100

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/api/health', timeout=3)"

CMD ["hr-assistant", "--host", "0.0.0.0", "--port", "8100"]
