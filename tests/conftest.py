import asyncio
import os
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

# Allow insecure default SECRET_KEY in tests
os.environ.setdefault("ENVIRONMENT", "development")

from app.models import User


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
def mock_user():
    user = MagicMock(spec=User)
    user.id = uuid.uuid4()
    user.email = "test@example.com"
    user.is_admin = False
    user.account_type = "personal"
    return user


@pytest.fixture
def client(mock_user):
    """Create a test client with mocked dependencies."""
    with patch("app.main._run_startup_checks", new_callable=AsyncMock):
        # Disable rate limiting in tests (no Redis available)
        from app.rate_limit import limiter

        limiter.enabled = False

        from app.api.auth import get_current_user
        from app.csrf import require_csrf_token
        from app.main import create_app

        app = create_app()
        app.dependency_overrides[get_current_user] = lambda: mock_user
        app.dependency_overrides[require_csrf_token] = lambda: None

        with TestClient(app) as c:
            yield c

        app.dependency_overrides.clear()
        limiter.enabled = True
