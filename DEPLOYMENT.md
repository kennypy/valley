# Valley — Production Deployment Guide

## Prerequisites

- Docker Engine 24+ and Docker Compose v2
- OpenSSL (for TLS certificate generation)
- A server with at least 4GB RAM (8GB recommended for AI compression)

## Quick Start

### 1. Generate TLS Certificates

For demo/staging (self-signed):

```bash
make certs
```

For production, use Let's Encrypt:

```bash
certbot certonly --standalone -d yourdomain.com
cp /etc/letsencrypt/live/yourdomain.com/fullchain.pem nginx/ssl/cert.pem
cp /etc/letsencrypt/live/yourdomain.com/privkey.pem nginx/ssl/key.pem
```

### 2. Configure Environment

```bash
cp .env.production.example .env
```

Edit `.env` and replace all `CHANGE_ME` values with strong, unique secrets. Generate a secret key with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

### 3. Launch the Stack

```bash
make prod
```

This starts all services: nginx (TLS), API, worker, beat, PostgreSQL, Redis, and MinIO.

The API container automatically runs database migrations on startup.

### 4. Create Demo User

```bash
make seed-prod
```

This creates a demo admin account and prints the credentials.

### 5. Access the Dashboard

- **HTTPS**: `https://localhost` (or your domain)
- **Login** with the demo credentials
- Upload an image or video to test compression

## Architecture

```
Internet → Nginx (TLS :443) → FastAPI API (:8000)
                                    ├── PostgreSQL (:5432)
                                    ├── Redis (:6379)
                                    ├── MinIO/S3 (:9000)
                                    └── Celery Worker (compression queue)
```

## Common Operations

| Command | Description |
|---------|-------------|
| `make prod` | Start production stack |
| `make prod-logs` | Tail all service logs |
| `make stop` | Stop all services |
| `make seed-prod` | Create demo user |
| `make migrate-prod` | Run database migrations |
| `make certs` | Generate self-signed TLS certs |
| `make test` | Run test suite locally |
| `make clean` | Stop and remove all data volumes |

## Monitoring

Valley exposes a Prometheus metrics endpoint at `/metrics` (requires authentication).

Key metrics:
- `valley_jobs_completed_total` — completed compression jobs
- `valley_compression_ratio` — histogram of compression ratios
- `valley_processing_time_seconds` — job processing duration
- `valley_celery_queue_depth` — pending tasks in queue

Health checks:
- `GET /health` — API health (no auth)
- `GET /health/worker` — Celery worker status (no auth)

## Backups

### Database

```bash
docker compose -f docker-compose.prod.yml exec db \
  pg_dump -U valley valley > backup_$(date +%Y%m%d).sql
```

### Object Storage

```bash
# Using MinIO client
docker run --rm --network valley_valley-net \
  minio/mc alias set valley http://minio:9000 $S3_ACCESS_KEY $S3_SECRET_KEY
docker run --rm --network valley_valley-net \
  minio/mc mirror valley/valley-media ./backup-media/
```

## Scaling

### More Workers

Scale Celery workers for higher throughput:

```bash
docker compose -f docker-compose.prod.yml up -d --scale worker=3
```

### Database Tuning

Adjust in `.env`:
- `DB_POOL_SIZE` — connection pool size (default: 20)
- `DB_MAX_OVERFLOW` — overflow connections (default: 10)
- `DB_POOL_RECYCLE` — recycle connections after N seconds (default: 3600)

## Security Notes

- All secrets must be set via environment variables — never hardcode them
- TLS 1.3 is enforced via nginx
- CSRF protection is active on all state-changing endpoints
- Rate limiting is enabled (100 req/min default, 10/min for uploads)
- File uploads are validated by MIME type (libmagic), not file extension
- S3 objects are encrypted at rest (AES-256)
- Webhook URLs are validated against SSRF at creation and delivery time
