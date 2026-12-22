FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# The app runs as a normal user, not as root.
RUN useradd --create-home --uid 1000 appuser

WORKDIR /app

# Dependencies first: this layer is cached until requirements.txt changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# scripts/ and sql/ are needed because the loader runs inside this container.
COPY app ./app
COPY scripts ./scripts
COPY sql ./sql

# Folders the app user writes to: CSV files, the trained model, the Excel export.
RUN mkdir data models exports && chown appuser:appuser data models exports

USER appuser
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
