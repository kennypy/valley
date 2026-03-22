# Valley — Semantic Compression Service

Cloud service for semantic compression of images and video. Valley analyzes media content to identify regions of interest (faces, text, people, objects) and allocates more bits to important areas while aggressively compressing backgrounds.

## Key Features

- **Semantic quality mapping** — YOLO + SAM detect objects, assign per-region quality based on semantic importance
- **User-configurable priorities** — Declarative API: `{"face": 0.95, "text": 0.90, "background": 0.30}`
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

# Start all services
docker compose up --build

# API available at http://localhost:8000
# Dashboard at http://localhost:8000/
# MinIO console at http://localhost:9001
```

## API Usage

```bash
# Create a user and API key (use the setup script or API)
# Then upload a file:
curl -X POST http://localhost:8000/api/jobs/upload \
  -H "X-API-Key: valley_your_key_here" \
  -F "file=@photo.jpg" \
  -F "quality_preset=medium" \
  -F "use_ai_compression=true" \
  -F 'semantic_priorities={"face": 0.95, "text": 0.90, "background": 0.30}'

# Check job status
curl http://localhost:8000/api/jobs/{job_id} -H "X-API-Key: valley_your_key_here"

# Download compressed file
curl http://localhost:8000/api/jobs/{job_id}/download -H "X-API-Key: valley_your_key_here"
```

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/jobs/upload` | Upload file for compression |
| GET | `/api/jobs/{id}` | Get job status |
| GET | `/api/jobs/{id}/download` | Get presigned download URL |
| GET | `/api/jobs` | List jobs (paginated) |
| DELETE | `/api/jobs/{id}` | Delete job |
| GET | `/api/stats/summary` | Aggregate stats |
| GET | `/api/stats/recent` | Recent completed jobs |
| GET | `/health` | Health check |

## Security

- AES-256 encryption at rest (MinIO SSE-S3)
- TLS 1.3 in transit (via reverse proxy in production)
- API key authentication with bcrypt hashing
- Per-key rate limiting
- MIME type validation via libmagic (not file extensions)
- Filename sanitization, no shell injection vectors
- Non-root Docker containers
- Security headers (CSP, X-Frame-Options, HSTS)

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest tests/

# Lint
ruff check .
```
