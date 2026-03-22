import asyncio
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.models import ApiKey, User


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
    return user


@pytest.fixture
def client(mock_user):
    """Create a test client with mocked dependencies."""
    with patch("app.storage.ensure_bucket", new_callable=AsyncMock):
        # Disable rate limiting in tests (no Redis available)
        from app.rate_limit import limiter

        limiter.enabled = False

        from app.api.auth import get_current_user
        from app.main import create_app

        app = create_app()
        app.dependency_overrides[get_current_user] = lambda: mock_user

        with TestClient(app) as c:
            yield c

        app.dependency_overrides.clear()
        limiter.enabled = True
