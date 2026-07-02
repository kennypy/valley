"""Tests for admin API endpoints."""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.models import User


@pytest.fixture
def admin_user():
    """Mock admin user."""
    user = MagicMock(spec=User)
    user.id = uuid.uuid4()
    user.email = "admin@valley.local"
    user.is_admin = True
    user.account_type = "personal"
    return user


@pytest.fixture
def admin_client(admin_user):
    """Test client with admin user."""
    with patch("app.main._run_startup_checks", new_callable=AsyncMock):
        from app.rate_limit import limiter

        limiter.enabled = False

        from app.api.auth import get_current_user
        from app.csrf import require_csrf_token
        from app.main import create_app

        app = create_app()
        app.dependency_overrides[get_current_user] = lambda: admin_user
        app.dependency_overrides[require_csrf_token] = lambda: None

        with TestClient(app) as c:
            yield c

        app.dependency_overrides.clear()
        limiter.enabled = True


class TestAdminAccess:
    def test_non_admin_gets_403(self, client):
        """Non-admin user should get 403 on admin endpoints."""
        response = client.get("/api/admin/users")
        assert response.status_code == 403

    def test_non_admin_gets_403_on_orgs(self, client):
        """Non-admin user should get 403 on admin org endpoint."""
        response = client.get("/api/admin/orgs")
        assert response.status_code == 403


class TestAdminPaginationBounds:
    @pytest.mark.parametrize("params", ["page=0", "page=-1", "per_page=0", "per_page=100000"])
    def test_list_users_rejects_out_of_range_pagination(self, admin_client, params):
        response = admin_client.get(f"/api/admin/users?{params}")
        assert response.status_code == 422

    @pytest.mark.parametrize("params", ["page=0", "per_page=0", "per_page=100000"])
    def test_list_orgs_rejects_out_of_range_pagination(self, admin_client, params):
        response = admin_client.get(f"/api/admin/orgs?{params}")
        assert response.status_code == 422


class TestAdminUsers:
    @patch("app.api.admin.get_db")
    def test_list_users(self, mock_get_db, admin_client):
        """Admin should be able to list all users."""
        mock_session = AsyncMock()

        # Mock count query
        mock_count_result = MagicMock()
        mock_count_result.scalar_one.return_value = 2

        # Mock user query
        mock_user1 = MagicMock(spec=User)
        mock_user1.id = uuid.uuid4()
        mock_user1.email = "user1@test.com"
        mock_user1.is_admin = False
        mock_user1.account_type = "personal"
        mock_user1.created_at = "2026-01-01T00:00:00Z"
        mock_user1.api_keys = []
        mock_user1.memberships = []

        mock_user2 = MagicMock(spec=User)
        mock_user2.id = uuid.uuid4()
        mock_user2.email = "user2@test.com"
        mock_user2.is_admin = True
        mock_user2.account_type = "business"
        mock_user2.created_at = "2026-01-02T00:00:00Z"
        mock_user2.api_keys = []
        mock_user2.memberships = []

        mock_users_result = MagicMock()
        mock_users_result.scalars.return_value.all.return_value = [
            mock_user1,
            mock_user2,
        ]

        mock_session.execute.side_effect = [mock_count_result, mock_users_result]

        from app.database import get_db

        admin_client.app.dependency_overrides[get_db] = lambda: mock_session

        response = admin_client.get("/api/admin/users")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        assert len(data["users"]) == 2
        assert data["users"][0]["email"] == "user1@test.com"

        admin_client.app.dependency_overrides.pop(get_db, None)

    @patch("app.api.admin.get_db")
    def test_get_user_not_found(self, mock_get_db, admin_client):
        """Getting a non-existent user should return 404."""
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_session.execute.return_value = mock_result

        from app.database import get_db

        admin_client.app.dependency_overrides[get_db] = lambda: mock_session

        response = admin_client.get(f"/api/admin/users/{uuid.uuid4()}")
        assert response.status_code == 404

        admin_client.app.dependency_overrides.pop(get_db, None)

    @patch("app.api.admin.get_db")
    def test_create_user(self, mock_get_db, admin_client):
        """Admin should be able to create a new user."""
        mock_session = AsyncMock()

        # Email uniqueness check
        mock_existing = MagicMock()
        mock_existing.scalar_one_or_none.return_value = None

        # Created user
        new_user = MagicMock(spec=User)
        new_user.id = uuid.uuid4()
        new_user.email = "newuser@test.com"
        new_user.is_admin = False
        new_user.account_type = "personal"
        new_user.created_at = "2026-01-01T00:00:00Z"

        mock_session.execute.return_value = mock_existing

        from app.database import get_db

        admin_client.app.dependency_overrides[get_db] = lambda: mock_session

        with patch("app.api.admin.create_user", new_callable=AsyncMock) as mock_create:
            mock_create.return_value = new_user
            response = admin_client.post(
                "/api/admin/users",
                json={
                    "email": "newuser@test.com",
                    "password": "securepass123",
                },
            )

        assert response.status_code == 201
        data = response.json()
        assert data["email"] == "newuser@test.com"

        admin_client.app.dependency_overrides.pop(get_db, None)

    @patch("app.api.admin.get_db")
    def test_create_user_duplicate_email(self, mock_get_db, admin_client):
        """Creating user with existing email should return 409."""
        mock_session = AsyncMock()
        mock_existing = MagicMock()
        mock_existing.scalar_one_or_none.return_value = MagicMock()  # existing user
        mock_session.execute.return_value = mock_existing

        from app.database import get_db

        admin_client.app.dependency_overrides[get_db] = lambda: mock_session

        response = admin_client.post(
            "/api/admin/users",
            json={"email": "existing@test.com", "password": "securepass123"},
        )
        assert response.status_code == 409

        admin_client.app.dependency_overrides.pop(get_db, None)


class TestAdminOrgs:
    @patch("app.api.admin.get_db")
    def test_list_orgs(self, mock_get_db, admin_client):
        """Admin should be able to list all organizations."""
        mock_session = AsyncMock()

        mock_count_result = MagicMock()
        mock_count_result.scalar_one.return_value = 1

        mock_org = MagicMock()
        mock_org.id = uuid.uuid4()
        mock_org.name = "Test Org"
        mock_org.created_at = "2026-01-01T00:00:00Z"
        mock_org.memberships = [MagicMock(), MagicMock()]

        mock_orgs_result = MagicMock()
        mock_orgs_result.scalars.return_value.all.return_value = [mock_org]

        mock_session.execute.side_effect = [mock_count_result, mock_orgs_result]

        from app.database import get_db

        admin_client.app.dependency_overrides[get_db] = lambda: mock_session

        response = admin_client.get("/api/admin/orgs")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["orgs"][0]["name"] == "Test Org"
        assert data["orgs"][0]["member_count"] == 2

        admin_client.app.dependency_overrides.pop(get_db, None)


class TestAdminDashboardPages:
    def test_admin_page_loads(self, admin_client):
        """Admin dashboard page should render."""
        response = admin_client.get("/admin")
        assert response.status_code == 200
        assert "Admin Dashboard" in response.text

    def test_admin_users_page_loads(self, admin_client):
        """Admin users page should render."""
        response = admin_client.get("/admin/users")
        assert response.status_code == 200
        assert "Users" in response.text

    def test_admin_orgs_page_loads(self, admin_client):
        """Admin orgs page should render."""
        response = admin_client.get("/admin/orgs")
        assert response.status_code == 200
        assert "Organizations" in response.text
