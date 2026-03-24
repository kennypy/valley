#!/usr/bin/env python3
"""Auto-seed a development admin user on first startup.

This script is called from docker-entrypoint.sh in development mode.
It creates an admin user with a default API key if no users exist yet.
"""

import sys
import uuid

sys.path.insert(0, ".")

from app.config import settings


def main() -> None:
    if settings.ENVIRONMENT != "development":
        return

    from app.api.auth import (
        _extract_prefix,
        generate_api_key,
        hash_api_key,
        hash_password,
    )
    from app.database import SyncSessionLocal
    from app.models import ApiKey, User

    session = SyncSessionLocal()
    try:
        user_count = session.query(User).count()
        if user_count > 0:
            return

        # Create admin user
        user = User(
            id=uuid.uuid4(),
            email="admin@valley.local",
            password_hash=hash_password("valleyadmin"),
            is_admin=True,
            account_type="personal",
        )
        session.add(user)
        session.flush()

        # Create API key
        raw_key = generate_api_key()
        api_key = ApiKey(
            id=uuid.uuid4(),
            user_id=user.id,
            key_hash=hash_api_key(raw_key),
            key_prefix=_extract_prefix(raw_key),
            name="dev-default",
        )
        session.add(api_key)
        session.commit()

        print()
        print("=" * 54)
        print("  Valley Dev Admin Created")
        print("=" * 54)
        print("  Email:     admin@valley.local")
        print("  Password:  valleyadmin")
        print(f"  API Key:   {raw_key}")
        print("  Dashboard: http://localhost:8000/login")
        print("=" * 54)
        print()

    except Exception as e:
        session.rollback()
        print(f"Seed error: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        session.close()


if __name__ == "__main__":
    main()
