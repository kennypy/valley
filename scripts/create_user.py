#!/usr/bin/env python3
"""Create a user and API key for Valley.

Usage:
    python scripts/create_user.py --email admin@valley.local --password valleyadmin --admin
    python scripts/create_user.py --email user@example.com --password mypassword
"""

import argparse
import sys
import uuid

# Add project root to path
sys.path.insert(0, ".")

from app.config import settings
from app.database import SyncSessionLocal
from app.models import ApiKey, User


def main():
    parser = argparse.ArgumentParser(description="Create a Valley user and API key")
    parser.add_argument("--email", required=True, help="User email address")
    parser.add_argument("--password", required=True, help="User password")
    parser.add_argument("--admin", action="store_true", help="Make user an admin")
    parser.add_argument("--key-name", default="default", help="API key name")
    args = parser.parse_args()

    from app.api.auth import generate_api_key, hash_api_key, hash_password

    session = SyncSessionLocal()
    try:
        # Check if user already exists
        existing = session.query(User).filter(User.email == args.email).first()
        if existing:
            print(f"User {args.email} already exists (id: {existing.id})")
            # Create a new API key for existing user
            raw_key = generate_api_key()
            api_key = ApiKey(
                id=uuid.uuid4(),
                user_id=existing.id,
                key_hash=hash_api_key(raw_key),
                name=args.key_name,
            )
            session.add(api_key)
            session.commit()
            print(f"New API key created: {raw_key}")
            return

        # Create user
        user = User(
            id=uuid.uuid4(),
            email=args.email,
            password_hash=hash_password(args.password),
            is_admin=args.admin,
        )
        session.add(user)
        session.flush()

        # Create API key
        raw_key = generate_api_key()
        api_key = ApiKey(
            id=uuid.uuid4(),
            user_id=user.id,
            key_hash=hash_api_key(raw_key),
            name=args.key_name,
        )
        session.add(api_key)
        session.commit()

        print(f"User created: {args.email} (id: {user.id}, admin: {args.admin})")
        print(f"API key: {raw_key}")
        print()
        print("Use this key in requests:")
        print(f'  curl -H "X-API-Key: {raw_key}" http://localhost:8000/api/jobs')
        print()
        print("Or set it in the dashboard:")
        print(f"  localStorage.setItem('valley_api_key', '{raw_key}')")

    except Exception as e:
        session.rollback()
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        session.close()


if __name__ == "__main__":
    main()
