FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    # WeasyPrint runtime libraries (Pango/Cairo/GDK-PixBuf) for the
    # Documentation Management PDF export (DOCUMENTATION_MANAGEMENT.md).
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libpangoft2-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    libcairo2 \
    libffi-dev \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

# ASGI (see docs/AGENTS_ENGINE.md) — gunicorn is the process manager; the
# uvicorn worker class serves both the HTTP app and the WebSocket layer
# (config/asgi.py). Celery uses its own command (docker-compose), unaffected
# by this CMD.
CMD ["gunicorn", "config.asgi:application", "-k", "uvicorn.workers.UvicornWorker", "--workers", "2", "--bind", "0.0.0.0:8000", "--timeout", "120", "--graceful-timeout", "120", "--keep-alive", "75"]
