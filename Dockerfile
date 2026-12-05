FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# SEC-06: Dedicated non-root runtime user (UID/GID 10001)
RUN groupadd -g 10001 meridix && useradd -u 10001 -g meridix -m -s /usr/sbin/nologin meridix

COPY pyproject.toml README.md ./
COPY config ./config
COPY migrations ./migrations
COPY vendor ./vendor
COPY src ./src

RUN mkdir -p /app/data && pip install --no-cache-dir . && chown -R meridix:meridix /app

USER meridix
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
