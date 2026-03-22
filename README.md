# Valley — Semantic Compression Service

Cloud service for semantic compression of images and video. Valley analyzes media content to identify regions of interest (faces, text, people, objects) and allocates more bits to important areas while aggressively compressing backgrounds.

## Key Features

- **Semantic quality mapping** — YOLO + SAM detect objects, assign per-region quality based on semantic importance
- **User-configurable priorities** — Declarative API: `{"face": 0.95, "text": 0.90, "background": 0.30}`
- **Budget-Constrained Perceptual Rate Allocation (BCPRA)** — Novel algorithm that optimally distributes compression quality across semantic regions given a target file size budget via per-region R-D probing and Lagrangian optimization
- **Neural compression** — CompressAI (cheng2020-anchor) for AI-based image compression
- **Video ROI encoding** — FFmpeg addroi filter with semantic-aware quality offsets
- **Task-preservation guarantees** — Optional feedback loop validates OCR/face detection accuracy post-compression
- **Dashboard** — Web UI for uploading, monitoring jobs, and viewing compression statistics

## Architecture

- **API**: FastAPI + uvicorn (async)
- **Workers**: Celery + Redis (async task queue)
- **Storage**: MinIO (S3-compatible, AES-256 encrypted at rest)
- **Database**: PostgreSQL + SQLAlchemy 2.0 + Alembic
- **AI Models**: YOLOv8 (detection), SAM (segmentation), CompressAI (neural compression)
- **Video**: FFmpeg with libx265 + addroi ROI-based quality

## Quick Start

```bash
# Copy environment config
cp .env.example .env

# Create a user and API key
python scripts/create_user.py --email admin@valley.local --password valleyadmin --admin

# Start all services
docker compose up --build

# API available at http://localhost:8000
# Dashboard at http://localhost:8000/
# MinIO console at http://localhost:9001
```

## Dashboard

| Route | Description |
|-------|-------------|
| `/` | Job list with drag-and-drop upload form |
| `/jobs/{id}` | Job detail with before/after image preview |
| `/stats` | Compression statistics with Chart.js charts |
| `/setup` | API key management (store/clear key in browser) |

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/jobs/upload` | Upload file for compression (rate limited: 10/min, supports BCPRA target sizing) |
| GET | `/api/jobs/{id}` | Get job status |
| GET | `/api/jobs/{id}/download` | Get presigned download URL |
| GET | `/api/jobs/{id}/preview` | Get presigned URLs for original + compressed |
| GET | `/api/jobs` | List jobs (paginated) |
| DELETE | `/api/jobs/{id}` | Delete job + S3 objects |
| GET | `/api/stats/summary` | Aggregate stats |
| GET | `/api/stats/recent` | Recent completed jobs |
| GET | `/health` | Health check |

All API endpoints require `X-API-Key` header and are rate limited (default: 100/min).

## API Usage

```bash
# Create a user and API key
python scripts/create_user.py --email you@example.com --password yourpassword

# Upload a file
curl -X POST http://localhost:8000/api/jobs/upload \
  -H "X-API-Key: valley_your_key_here" \
  -F "file=@photo.jpg" \
  -F "quality_preset=medium" \
  -F "use_ai_compression=true" \
  -F 'semantic_priorities={"face": 0.95, "text": 0.90, "background": 0.30}'

# Upload with BCPRA target file size (optimal quality allocation)
curl -X POST http://localhost:8000/api/jobs/upload \
  -H "X-API-Key: valley_your_key_here" \
  -F "file=@photo.jpg" \
  -F "target_size_bytes=50000"

# Upload with BCPRA target compression ratio (e.g., 10x)
curl -X POST http://localhost:8000/api/jobs/upload \
  -H "X-API-Key: valley_your_key_here" \
  -F "file=@photo.jpg" \
  -F "target_compression_ratio=10.0"

# Check job status
curl http://localhost:8000/api/jobs/{job_id} -H "X-API-Key: valley_your_key_here"

# Download compressed file
curl http://localhost:8000/api/jobs/{job_id}/download -H "X-API-Key: valley_your_key_here"
```

## Scripts

| Script | Description |
|--------|-------------|
| `scripts/create_user.py` | Create user + API key (`--email`, `--password`, `--admin`) |
| `scripts/seed_test_data.py` | Seed DB with sample admin user and demo jobs |
| `scripts/cleanup_expired_jobs.py` | Delete jobs older than retention period (`--dry-run` supported) |

## Security

- AES-256 encryption at rest (MinIO SSE-S3)
- TLS 1.3 in transit (nginx reverse proxy config in `nginx/`)
- API key authentication with bcrypt hashing
- Per-endpoint rate limiting via slowapi (Redis-backed)
- CSRF tokens for dashboard forms (itsdangerous)
- MIME type validation via libmagic (not file extensions)
- Filename sanitization, no shell injection vectors
- Non-root Docker containers
- Security headers (CSP, X-Frame-Options, HSTS, X-Content-Type-Options)
- Request ID middleware for log correlation
- Structured JSON logging

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run all tests (187 tests)
pytest tests/ -v

# Run without integration tests
pytest tests/ -m "not integration" -v

# Lint
ruff check .

# Audit dependencies for vulnerabilities
pip-audit
```

## CI

GitHub Actions workflow (`.github/workflows/ci.yml`) runs on push/PR to main:
- `ruff check` — linting
- `pytest` — full test suite
- `pip-audit` — dependency vulnerability scanning
