"""Tests for database connect-args helpers."""

from unittest.mock import patch

import pytest

from app import database
from app.config import settings


class TestConnectArgs:
    def test_empty_sslmode_yields_no_args(self):
        with patch.object(settings, "DB_SSLMODE", ""):
            assert database._connect_args() == {}
            assert database._sync_connect_args() == {}

    def test_require_maps_to_driver_args(self):
        with patch.object(settings, "DB_SSLMODE", "require"):
            assert database._connect_args() == {"ssl": "require"}
            assert database._sync_connect_args() == {"sslmode": "require"}

    @pytest.mark.parametrize("mode", ["disable", "allow", "prefer", "verify-ca", "verify-full"])
    def test_all_libpq_modes_accepted(self, mode):
        with patch.object(settings, "DB_SSLMODE", mode):
            assert database._connect_args() == {"ssl": mode}
            assert database._sync_connect_args() == {"sslmode": mode}

    def test_invalid_sslmode_fails_fast(self):
        with patch.object(settings, "DB_SSLMODE", "requird"):
            with pytest.raises(RuntimeError, match="Invalid DB_SSLMODE"):
                database._connect_args()
            with pytest.raises(RuntimeError, match="Invalid DB_SSLMODE"):
                database._sync_connect_args()

    def test_asyncpg_parses_all_valid_modes(self):
        """asyncpg must accept every mode we allow for the async engine."""
        from asyncpg.connect_utils import SSLMode

        for mode in database._VALID_SSLMODES:
            SSLMode.parse(mode)
