.PHONY: dev prod stop migrate seed test certs logs clean

# Development
dev:
	docker compose up --build

dev-d:
	docker compose up --build -d

# Production
prod:
	docker compose -f docker-compose.prod.yml up --build -d

prod-logs:
	docker compose -f docker-compose.prod.yml logs -f

stop:
	docker compose down
	docker compose -f docker-compose.prod.yml down

# Database
migrate:
	docker compose exec api alembic upgrade head

migrate-prod:
	docker compose -f docker-compose.prod.yml exec api alembic upgrade head

# Demo setup
seed:
	docker compose exec api python scripts/demo_setup.sh

seed-prod:
	docker compose -f docker-compose.prod.yml exec api bash scripts/demo_setup.sh

# Testing
test:
	pip install -e ".[worker]" 2>/dev/null || true
	pytest tests/ -v

lint:
	ruff check .

# TLS certificates
certs:
	bash scripts/generate-certs.sh

# Logs
logs:
	docker compose logs -f

# Cleanup
clean:
	docker compose down -v
	docker compose -f docker-compose.prod.yml down -v
