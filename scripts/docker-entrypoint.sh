#!/bin/bash
set -e

echo "Valley API — starting up..."

# Wait for database to be ready
echo "Waiting for database..."
MAX_RETRIES=30
RETRY=0
until pg_isready -h "${DB_HOST:-db}" -p "${DB_PORT:-5432}" -U "${DB_USER:-valley}" -q 2>/dev/null; do
    RETRY=$((RETRY + 1))
    if [ "$RETRY" -ge "$MAX_RETRIES" ]; then
        echo "ERROR: Database not ready after ${MAX_RETRIES} attempts. Exiting."
        exit 1
    fi
    echo "  Database not ready (attempt $RETRY/$MAX_RETRIES), waiting..."
    sleep 2
done
echo "Database is ready."

# Run Alembic migrations
echo "Running database migrations..."
alembic upgrade head
echo "Migrations complete."

# Seed dev admin user if no users exist (development only)
if [ "${ENVIRONMENT}" = "development" ]; then
    echo "Checking for dev admin seed..."
    python scripts/seed_dev_admin.py
fi

# Trust X-Forwarded-For/X-Real-IP from the reverse proxy so rate limiting
# and audit logs see the real client IP. "*" is safe here because port 8000
# is only reachable from inside the compose network (nginx is the only
# published entrypoint); narrow it via FORWARDED_ALLOW_IPS if the API port
# is ever exposed directly.
FORWARDED_ALLOW_IPS="${FORWARDED_ALLOW_IPS:-*}"

# Dev mode: single process with --reload for live code changes
if [ "${ENVIRONMENT}" = "development" ]; then
    echo "Starting uvicorn in development mode (--reload)..."
    exec uvicorn app.main:app \
        --host 0.0.0.0 \
        --port 8000 \
        --reload \
        --proxy-headers \
        --forwarded-allow-ips "$FORWARDED_ALLOW_IPS" \
        --log-level info
fi

# Production mode: multi-worker
if [ -z "$WEB_CONCURRENCY" ]; then
    CPU_COUNT=$(nproc 2>/dev/null || echo 2)
    WEB_CONCURRENCY=$(( CPU_COUNT * 2 + 1 ))
    if [ "$WEB_CONCURRENCY" -gt 8 ]; then
        WEB_CONCURRENCY=8
    fi
fi

echo "Starting uvicorn with $WEB_CONCURRENCY workers..."
exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port 8000 \
    --workers "$WEB_CONCURRENCY" \
    --proxy-headers \
    --forwarded-allow-ips "$FORWARDED_ALLOW_IPS" \
    --access-log \
    --log-level info
