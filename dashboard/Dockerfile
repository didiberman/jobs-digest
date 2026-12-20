# Build context is the repo root (see cloudbuild.yaml).
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
WORKDIR /app
COPY dashboard/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY shared/config.py shared/balances.py dashboard/app.py ./
COPY dashboard/templates ./templates
ENV PYTHONUNBUFFERED=1
USER nobody
CMD ["sh", "-c", "exec gunicorn --bind :$PORT --workers 1 --threads 8 --timeout 60 app:app"]
