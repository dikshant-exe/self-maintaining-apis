FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    API_STEWARD_DB=/data/api-steward.sqlite3

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY frontend ./frontend
RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /data \
    && chown -R app:app /app /data

USER app
EXPOSE 8000
CMD ["uvicorn", "api_steward.main:app", "--host", "0.0.0.0", "--port", "8000", "--app-dir", "src"]
