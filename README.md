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
- **Admin panel** — User and organization management for super admins

## Architecture

- **API**: FastAPI + uvicorn (async)
- **Workers**: Celery + Redis (async task queue)
- **Storage**: MinIO (S3-compatible, AES-256 encrypted at rest)
- **Database**: PostgreSQL + SQLAlchemy 2.0 + Alembic
- **AI Models**: YOLOv8 (detection), SAM (segmentation), CompressAI (neural compression)
- **Video**: FFmpeg with libx265 + addroi ROI-based quality

## Quick Start

```bash
# 1. Copy environment config
cp .env.example .env

# 2. Start all services
docker compose up --build

# 3. Done! A dev admin is auto-seeded on first startup.
#    Check the logs for credentials:
#
#    ======================================================
#      Valley Dev Admin Created
#    ======================================================
#      Email:     admin@valley.local
#      Password:  valleyadmin
#      API Key:   valley_xxxxx...
#      Dashboard: http://localhost:8000/login
#    ======================================================

# 4. Open the dashboard and login
#    http://localhost:8000/login
```

**Services:**

| URL | Service |
|-----|---------|
| http://localhost:8000 | Dashboard & API |
| http://localhost:8000/login | Login page |
| http://localhost:8000/admin | Admin panel (after login) |
| http://localhost:9001 | MinIO console (minioadmin/minioadmin) |

## Authentication

Valley supports three authentication methods:

| Method | Header/Mechanism | Use Case |
|--------|-----------------|----------|
| **JWT Bearer** | `Authorization: Bearer <token>` | Programmatic clients, obtained from `/api/auth/login` |
| **API Key** | `X-API-Key: valley_xxxxx` | CLI tools, automation, server-to-server |
| **Cookie session** | Automatic (HttpOnly cookies) | Dashboard — set on login, no manual setup needed |

After logging in via the dashboard, cookies handle authentication automatically. API clients can use Bearer tokens or API keys.

## Dashboard

| Route | Description |
|-------|-------------|
| `/` | Job list with drag-and-drop upload form |
| `/jobs/{id}` | Job detail with before/after image preview |
| `/stats` | Compression statistics with Chart.js charts |
| `/setup` | API key management (store/clear key in browser) |
| `/login` | Login form |
| `/register` | Registration form |
| `/admin` | Admin dashboard (admin users only) |
| `/admin/users` | User management — create, toggle admin, generate API keys |
| `/admin/orgs` | Organization list |

## API Endpoints

### Jobs

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/jobs/upload` | Upload file for compression (rate limited: 10/min) |
| GET | `/api/jobs/{id}` | Get job status |
| GET | `/api/jobs/{id}/download` | Get presigned download URL |
| GET | `/api/jobs/{id}/preview` | Get presigned URLs for original + compressed |
| GET | `/api/jobs` | List jobs (paginated) |
| DELETE | `/api/jobs/{id}` | Delete job + S3 objects |

### Auth

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/auth/register` | Create account (returns JWT + sets cookies) |
| POST | `/api/auth/login` | Login (returns JWT + sets cookies) |
| POST | `/api/auth/refresh` | Rotate refresh token |
| POST | `/api/auth/logout` | Revoke refresh token + clear cookies |
| GET | `/api/auth/me` | Current user profile |
| GET | `/api/auth/csrf-token` | Get CSRF token for form submissions |

### Admin (requires `is_admin=True`)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/admin/users` | List all users (paginated) |
| GET | `/api/admin/users/{id}` | Get user detail |
| PUT | `/api/admin/users/{id}` | Update user (toggle admin) |
| POST | `/api/admin/users` | Create new user |
| POST | `/api/admin/users/{id}/api-keys` | Create API key for user |
| GET | `/api/admin/orgs` | List all organizations |

### Other

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/stats/summary` | Aggregate compression stats |
| GET | `/api/stats/recent` | Recent completed jobs |
| GET | `/health` | Health check (no auth) |
| GET | `/metrics` | Prometheus metrics (token-protected in production) |

All API endpoints (except `/health` and `/metrics`) require authentication and are rate limited.

## API Usage

```bash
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
| `scripts/seed_dev_admin.py` | Auto-seeds dev admin on first startup (called by docker-entrypoint.sh) |
| `scripts/create_user.py` | Create user + API key (`--email`, `--password`, `--admin`) |
| `scripts/seed_test_data.py` | Seed DB with sample admin user and demo jobs |
| `scripts/cleanup_expired_jobs.py` | Delete jobs older than retention period (`--dry-run` supported) |

## Security

- AES-256 encryption at rest (MinIO SSE-S3)
- TLS 1.3 in transit (nginx reverse proxy config in `nginx/`)
- JWT + API key dual authentication with bcrypt hashing
- HttpOnly, SameSite=Lax cookies for dashboard sessions
- Per-endpoint rate limiting via slowapi (Redis-backed)
- CSRF tokens for all state-changing requests (itsdangerous)
- MIME type validation via libmagic (not file extensions)
- Filename sanitization, no shell injection vectors
- Non-root Docker containers
- Security headers (CSP with nonces, X-Frame-Options, X-Content-Type-Options)
- Request ID middleware for log correlation
- Structured JSON logging in production
- Production startup guards for insecure default credentials
- Bearer token auth on `/metrics` endpoint (via `METRICS_TOKEN`)

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run all tests
ENVIRONMENT=development python -m pytest tests/ -v

# Lint and format
ruff check .
ruff format --check .

# Audit dependencies for vulnerabilities
pip-audit --skip-editable
```

## CI

GitHub Actions workflow (`.github/workflows/ci.yml`) runs on push/PR to main:
- `ruff check .` + `ruff format --check .` — linting and formatting
- `pytest` — full test suite
- `pip-audit` — dependency vulnerability scanning
