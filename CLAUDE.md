# CLAUDE.md — Valley Project Instructions

## Security Standards

All code changes to this repository MUST comply with the following security standards. These are mandatory, not optional.

### SSRF Prevention
All outbound HTTP requests to user-provided URLs (e.g., webhooks) must:
- Validate scheme is `http` or `https`
- Resolve the hostname and reject private, loopback, link-local, and reserved IP addresses
- Validate at both input time (creation) and request time (delivery) to defend against DNS rebinding
- See `app/api/webhooks.py:validate_webhook_url()` for the reference implementation

### No String-Interpolated JSON
Always use `json.dumps()` to construct JSON responses. Never use f-strings, `str.format()`, or string concatenation to build JSON — this causes injection vulnerabilities.

### Secret Management
- Never use insecure default values for secrets in production
- All secrets (SECRET_KEY, database passwords, S3 credentials, Redis passwords) must come from environment variables
- Startup must fail with a clear error if critical secrets use default values outside `ENVIRONMENT=development`
- Never commit secrets to version control, including in `.env` files, Dockerfiles, or test fixtures

### CSRF Protection
- CSRF tokens are required on all state-changing endpoints (POST, PUT, DELETE)
- CSRF validation is skipped ONLY when the `X-API-Key` header is present (API clients are immune to CSRF)
- Never rely on `Origin` or `Referer` header detection to decide whether to enforce CSRF — these headers can be stripped
- See `app/csrf.py:require_csrf_token()` for the reference implementation

### Content Security Policy & CORS
- Never add `'unsafe-inline'` to `script-src` in the CSP header
- `'unsafe-inline'` is acceptable for `style-src` only when necessary
- Never use `data:` in `img-src`
- CORS `allow_headers` must be an explicit allowlist (e.g., `["Content-Type", "X-API-Key", "X-CSRF-Token"]`), never `["*"]`
- CORS `allow_methods` must list only the methods actually used

### Rate Limiting
- Rate limit bucket keys must use a hash of the full API key (`hashlib.sha256`), not a prefix or substring
- This prevents cross-user rate limit bucket collisions
- See `app/rate_limit.py:_get_rate_limit_key()` for the reference implementation

### Memory Safety for File Uploads
- File uploads must be read in chunks (e.g., 1MB) with early abort when the size limit is exceeded
- Never call `await file.read()` to load an entire upload into memory before checking its size
- See `app/api/jobs.py:upload_file()` for the reference implementation

### SQL Injection Prevention
- Always use SQLAlchemy ORM with parameterized queries
- Never construct raw SQL with f-strings, `str.format()`, or string concatenation
- If raw SQL is truly necessary, use `sqlalchemy.text()` with bound parameters

### Authentication & Authorization
- All API endpoints (except `/health` and `/metrics`) must require authentication via the `get_current_user` FastAPI dependency
- All database queries for user data must filter by `user_id` to enforce tenant isolation — users must never be able to access another user's jobs, webhooks, or API keys
- New endpoints must include `user: User = Depends(get_current_user)` and filter queries with `.where(..., Model.user_id == user.id)`

### Password & API Key Hashing
- Use `bcrypt` for all password and API key hashing (via `bcrypt.hashpw` / `bcrypt.checkpw`)
- Never store plaintext passwords, API keys, or webhook secrets in the database
- Use `secrets.token_urlsafe(32)` for API key generation — never use `random`, `uuid4`, or other non-cryptographic sources

### Input Validation
- Validate file MIME types using `python-magic` (libmagic header inspection), not file extensions
- Sanitize uploaded filenames to strip path traversal characters (`\x00`, `/`, `\\`) and limit length
- Enforce configurable limits for file size, image pixel count, and video duration/resolution
- Validate JSON input structure with Pydantic schemas, not just `json.loads()`

### Subprocess Safety
- Always use list-based command construction for `subprocess.run()` and `subprocess.Popen()` — never use `shell=True`
- Never interpolate user input directly into command arguments
- Always set a `timeout` on subprocess calls

### Security Headers
All HTTP responses must include these headers (enforced via `SecurityHeadersMiddleware`):
- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `X-XSS-Protection: 1; mode=block`
- `Referrer-Policy: strict-origin-when-cross-origin`
- `Content-Security-Policy` (see CSP rules above)

### S3/Storage Encryption
- All S3 uploads must include `ServerSideEncryption: AES256` in `ExtraArgs`
- Presigned URLs must have bounded expiry times (configured via `PRESIGNED_URL_EXPIRY`)
- Never generate presigned URLs without an expiry

### Webhook Signatures
- All webhook payloads must be signed with HMAC-SHA256 using the webhook's secret
- Include the signature in the `X-Valley-Signature` header
- Include the event type in the `X-Valley-Event` header

### Error Handling
- Never expose internal stack traces, file paths, or system details in API error responses
- Truncate error messages before including them in responses (e.g., `str(e)[:200]`)
- Use structured logging for internal error details, not HTTP response bodies

### Docker Security
- Containers must run as a non-root user (e.g., `valley`)
- Do not expose unnecessary ports
- Do not embed production secrets in Dockerfiles or docker-compose files
- Use multi-stage builds to minimize image attack surface

### Database Connections
- Use `DB_SSLMODE=require` in production to encrypt database connections
- Configure connection pool limits (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_RECYCLE`) to prevent resource exhaustion

### Dependency Security
- Run `pip-audit` in CI to catch known vulnerabilities
- Keep dependencies pinned and regularly updated
- Review new dependencies for security implications before adding them

### Logging
- Use structured JSON logging (see `app/logging_config.py`)
- Never log secrets, API keys, passwords, or full credentials
- Include request IDs (`X-Request-ID`) in log entries for audit trail correlation
- Log security-relevant events (authentication failures, CSRF rejections, SSRF blocks)

### Cookie-Based Authentication
- Dashboard login/register sets `HttpOnly`, `SameSite=Lax` cookies (`valley_access` and `valley_refresh`)
- `get_current_user()` checks auth in order: Bearer header → API key header → `valley_access` cookie
- Cookie-based requests MUST still pass CSRF validation (cookies don't set `X-API-Key` or `Authorization` headers, so `require_csrf_token()` enforces CSRF automatically)
- `Secure` flag is enabled only when `ENVIRONMENT != "development"` (localhost uses HTTP)
- The `valley_refresh` cookie has `Path=/api/auth` so it's only sent to auth endpoints
- See `app/api/accounts.py:_set_auth_cookies()` for the reference implementation

### Admin Endpoints
- All admin endpoints (`/api/admin/*`) must use the `require_admin` dependency, which checks `user.is_admin == True`
- Admin endpoints are exempt from tenant isolation (they intentionally query across all users/orgs)
- Admin endpoints must still be rate limited and require CSRF on state-changing operations
- See `app/api/admin.py:require_admin()` for the reference implementation

---

## Development Setup

The development environment auto-seeds on first startup. No manual user creation is needed.

### Quick Start
```bash
cp .env.example .env
docker compose up --build
# Open http://localhost:8000/login
# Login with admin@valley.local / valleyadmin
```

### How Auto-Seed Works
- `scripts/seed_dev_admin.py` runs from `docker-entrypoint.sh` after Alembic migrations
- Only runs when `ENVIRONMENT=development` AND no users exist in the database (idempotent)
- Creates `admin@valley.local` with password `valleyadmin`, `is_admin=True`, and a dev API key
- Credentials are printed to the Docker logs on first startup
- The script uses the same `hash_password()`, `generate_api_key()`, `hash_api_key()` functions as production code

### Adding New Scripts
When adding new seed or management scripts:
- Use `SyncSessionLocal` from `app.database` (not async) for standalone scripts
- Always set `key_prefix=_extract_prefix(raw_key)` when creating API keys (required for fast lookup)
- Guard development-only scripts with `if settings.ENVIRONMENT != "development": return`

---

## Pre-Push Checklist

Every change MUST pass these checks locally before committing. Do not push code that fails any of these steps.

### 1. Lint and Format
```bash
ruff check .
ruff format --check .
```
Run both — `ruff check` catches lint errors, `ruff format --check` catches formatting violations. If format fails, run `ruff format .` to fix, then commit the formatting changes.

### 2. Run Tests
```bash
ENVIRONMENT=development python -m pytest tests/ -v
```
All tests must pass. When changing behavior that existing tests depend on (e.g., encrypting secrets, changing function signatures), update the corresponding test mocks and fixtures in the same commit.

### 3. Verify CI Configuration
If modifying `.github/workflows/ci.yml` or `pyproject.toml`:
- Confirm that any pinned dependency version actually exists on PyPI before committing (e.g., `pip index versions <package>`)
- Use `pip-audit --skip-editable` since `valley` is an internal package not published to PyPI
- If a CVE has no patched version available, use `--ignore-vuln <CVE-ID>` rather than pinning a nonexistent version
- Ensure the CI pipeline includes both `ruff check .` and `ruff format --check .`

### 4. Template and Middleware Changes
- When passing data from middleware to templates, always pass values explicitly in the template context dict — never rely on `request.state` propagation through `BaseHTTPMiddleware`
- See `app/dashboard/views.py:_ctx()` for the reference pattern
- CSP nonces must be passed as `csp_nonce` in the context and referenced as `{{ csp_nonce }}` in templates
- When adding external origins to CSP (e.g., S3 endpoints), add them to both `img-src` and `media-src` as needed

### 5. Webhook Secret Handling
- Webhook secrets are encrypted at rest using Fernet symmetric encryption (see `app/crypto.py`)
- Use `encrypt_secret()` when storing and `decrypt_secret()` when reading for HMAC signing
- Test mocks that set `mock_webhook.secret` must use `encrypt_secret("...")` not plaintext strings
