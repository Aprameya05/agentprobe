FROM python:3.12-slim AS base

RUN apt-get update && apt-get install -y \
    curl ca-certificates \
    --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Local / demo image (docker-compose, target: browser): adds headless Chromium so
# the API runs audits in-process instead of dispatching GitHub Actions workers.
FROM base AS browser

RUN pip install --no-cache-dir playwright==1.63.0 \
    && playwright install --with-deps --only-shell chromium

COPY . .

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]

# Default image (Render): no browser -- audits run on GitHub Actions workers.
FROM base

COPY . .

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
