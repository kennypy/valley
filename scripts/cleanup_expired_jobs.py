#!/usr/bin/env python3
"""Delete jobs older than JOB_RETENTION_DAYS.

Removes both S3 objects and database records.
Can be run via cron or Celery Beat.

Usage:
    python scripts/cleanup_expired_jobs.py
    python scripts/cleanup_expired_jobs.py --dry-run
"""

import argparse
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, ".")

from app.config import settings
from app.database import SyncSessionLocal
from app.models import Job
from app.storage import delete_file


def main():
    parser = argparse.ArgumentParser(description="Clean up expired Valley jobs")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be deleted")
    parser.add_argument(
        "--days",
        type=int,
        default=settings.JOB_RETENTION_DAYS,
        help=f"Delete jobs older than N days (default: {settings.JOB_RETENTION_DAYS})",
    )
    args = parser.parse_args()

    cutoff = datetime.now(timezone.utc) - timedelta(days=args.days)
    session = SyncSessionLocal()

    try:
        expired_jobs = (
            session.query(Job)
            .filter(Job.created_at < cutoff)
            .all()
        )

        if not expired_jobs:
            print(f"No jobs older than {args.days} days found.")
            return

        print(f"Found {len(expired_jobs)} expired jobs (older than {cutoff.isoformat()}):")

        deleted_count = 0
        s3_deleted = 0

        for job in expired_jobs:
            print(f"  {job.id} | {job.original_filename} | {job.status} | {job.created_at}")

            if args.dry_run:
                continue

            # Delete S3 objects
            for s3_key in [job.original_s3_key, job.compressed_s3_key]:
                if s3_key:
                    try:
                        delete_file(s3_key)
                        s3_deleted += 1
                    except Exception as e:
                        print(f"    Warning: failed to delete S3 key {s3_key}: {e}")

            session.delete(job)
            deleted_count += 1

        if not args.dry_run:
            session.commit()
            print(f"\nDeleted {deleted_count} jobs, {s3_deleted} S3 objects.")
        else:
            print(f"\n[DRY RUN] Would delete {len(expired_jobs)} jobs.")

    except Exception as e:
        session.rollback()
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        session.close()


if __name__ == "__main__":
    main()
