#!/usr/bin/env python3
"""Seed the database with test data for development.

Creates a default admin user, API key, and sample jobs.

Usage:
    python scripts/seed_test_data.py
"""

import sys
import uuid
from datetime import datetime, timezone

sys.path.insert(0, ".")

from app.api.auth import generate_api_key, hash_api_key, hash_password
from app.config import settings
from app.database import SyncSessionLocal
from app.models import ApiKey, Job, User


SAMPLE_JOBS = [
    {
        "status": "completed",
        "media_type": "image",
        "original_filename": "photo_portrait.jpg",
        "quality_preset": "high",
        "use_ai_compression": True,
        "input_size_bytes": 2_400_000,
        "output_size_bytes": 420_000,
        "compression_ratio": 5.71,
        "processing_time_sec": 3.2,
        "regions_detected": {"person": 1},
        "progress_pct": 100,
    },
    {
        "status": "completed",
        "media_type": "image",
        "original_filename": "product_shot.png",
        "quality_preset": "medium",
        "use_ai_compression": False,
        "input_size_bytes": 5_100_000,
        "output_size_bytes": 890_000,
        "compression_ratio": 5.73,
        "processing_time_sec": 1.8,
        "regions_detected": {"bottle": 1, "dining table": 1},
        "progress_pct": 100,
    },
    {
        "status": "completed",
        "media_type": "video",
        "original_filename": "presentation.mp4",
        "quality_preset": "medium",
        "use_ai_compression": False,
        "input_size_bytes": 45_000_000,
        "output_size_bytes": 12_500_000,
        "compression_ratio": 3.6,
        "processing_time_sec": 28.5,
        "regions_detected": {"person": 2, "laptop": 1, "tv": 1},
        "progress_pct": 100,
    },
    {
        "status": "failed",
        "media_type": "image",
        "original_filename": "corrupted.jpg",
        "quality_preset": "low",
        "use_ai_compression": True,
        "input_size_bytes": 150_000,
        "error_message": "PIL.UnidentifiedImageError: cannot identify image file",
    },
    {
        "status": "pending",
        "media_type": "image",
        "original_filename": "landscape.jpg",
        "quality_preset": "max",
        "use_ai_compression": True,
        "input_size_bytes": 8_200_000,
    },
]


def main():
    session = SyncSessionLocal()
    try:
        # Create admin user
        admin = session.query(User).filter(User.email == "admin@valley.local").first()
        if admin:
            print(f"Admin user already exists (id: {admin.id})")
        else:
            admin = User(
                id=uuid.uuid4(),
                email="admin@valley.local",
                password_hash=hash_password("valleyadmin"),
                is_admin=True,
            )
            session.add(admin)
            session.flush()
            print(f"Admin user created: admin@valley.local (id: {admin.id})")

        # Create API key
        raw_key = generate_api_key()
        api_key = ApiKey(
            id=uuid.uuid4(),
            user_id=admin.id,
            key_hash=hash_api_key(raw_key),
            name="seed-key",
        )
        session.add(api_key)
        session.flush()
        print(f"API key: {raw_key}")

        # Create sample jobs
        for job_data in SAMPLE_JOBS:
            job_id = uuid.uuid4()
            job = Job(
                id=job_id,
                user_id=admin.id,
                original_s3_key=f"originals/{job_id}/{job_data['original_filename']}",
                compressed_s3_key=(
                    f"compressed/{job_id}/output.webp"
                    if job_data.get("status") == "completed"
                    else None
                ),
                **job_data,
            )
            session.add(job)
            print(f"  Job: {job_data['original_filename']} ({job_data['status']})")

        session.commit()
        print()
        print(f"Seeded {len(SAMPLE_JOBS)} sample jobs.")
        print()
        print(f"Dashboard: http://localhost:8000/")
        print(f"Set API key: localStorage.setItem('valley_api_key', '{raw_key}')")

    except Exception as e:
        session.rollback()
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        session.close()


if __name__ == "__main__":
    main()
