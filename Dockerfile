FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FRIDAY_ENV=prod \
    FRIDAY_DB_PATH=/app/data/friday.db

WORKDIR /app

# Create dedicated non-root runtime user
RUN groupadd --system appgroup && useradd --system --gid appgroup --create-home appuser

# Install pinned dependencies first for optimal Docker layer caching
COPY requirements.lock ./
RUN pip install --upgrade pip && pip install -r requirements.lock

# Copy application code and seed reference data
COPY backend ./backend
COPY static ./static
COPY data/nse_equity_list.json ./data/nse_equity_list.json

RUN chown -R appuser:appgroup /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
