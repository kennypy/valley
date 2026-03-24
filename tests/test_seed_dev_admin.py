"""Tests for the dev admin seed script."""

from unittest.mock import MagicMock, patch


class TestSeedDevAdmin:
    @patch("app.database.SyncSessionLocal")
    def test_creates_admin_when_no_users(self, mock_session_cls, monkeypatch):
        """Should create admin user and API key when no users exist."""
        from app.config import settings

        monkeypatch.setattr(settings, "ENVIRONMENT", "development")

        mock_session = MagicMock()
        mock_session.query.return_value.count.return_value = 0
        mock_session_cls.return_value = mock_session

        from scripts.seed_dev_admin import main

        main()

        assert mock_session.add.call_count == 2
        mock_session.commit.assert_called_once()

    @patch("app.database.SyncSessionLocal")
    def test_skips_when_users_exist(self, mock_session_cls, monkeypatch):
        """Should skip seeding when users already exist."""
        from app.config import settings

        monkeypatch.setattr(settings, "ENVIRONMENT", "development")

        mock_session = MagicMock()
        mock_session.query.return_value.count.return_value = 5
        mock_session_cls.return_value = mock_session

        from scripts.seed_dev_admin import main

        main()

        mock_session.add.assert_not_called()
        mock_session.commit.assert_not_called()

    def test_skips_in_production(self, monkeypatch):
        """Should not run in non-development environments."""
        from app.config import settings

        monkeypatch.setattr(settings, "ENVIRONMENT", "production")

        from scripts.seed_dev_admin import main

        # Should return immediately without touching DB
        main()
