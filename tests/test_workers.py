"""Tests for Celery worker tasks."""

import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

import pytest


class TestCompressMediaTask:
    @patch("app.workers.tasks._get_db_session")
    @patch("app.workers.tasks.shutil")
    def test_task_sets_status_to_failed_on_error(self, mock_shutil, mock_get_session):
        """When compression fails, job status should be set to 'failed'."""
        from app.workers.tasks import compress_media

        job_id = str(uuid.uuid4())

        # Mock session and job
        mock_session = MagicMock()
        mock_job = MagicMock()
        mock_job.id = uuid.UUID(job_id)
        mock_job.original_filename = "test.jpg"
        mock_job.original_s3_key = f"originals/{job_id}/test.jpg"
        mock_job.media_type = "image"
        mock_job.quality_preset = "medium"
        mock_job.use_ai_compression = False
        mock_job.semantic_priorities = None
        mock_job.task_guarantees = None
        mock_job.input_size_bytes = 1000

        mock_session.query.return_value.filter.return_value.one.return_value = mock_job
        mock_get_session.return_value = mock_session

        # Simulate download failure - patch at module level and also patch
        # the task's retry to prevent actual Celery retry logic
        with patch("app.workers.tasks.Path"):
            with patch("app.storage.download_file_sync", side_effect=Exception("S3 down")):
                with patch("tempfile.mkdtemp", return_value="/tmp/valley_test"):
                    # Patch the task's retry and request to control retry behavior
                    compress_media.request.retries = 2
                    compress_media.max_retries = 2
                    compress_media.retry = MagicMock(side_effect=Exception("max retries"))

                    # Apply the task eagerly (synchronously)
                    try:
                        compress_media(job_id)
                    except Exception:
                        pass  # Expected - retry raises

        # Verify job was marked as failed
        assert mock_job.status == "failed"
        assert "S3 down" in mock_job.error_message
        mock_session.commit.assert_called()

    @patch("app.workers.tasks._get_db_session")
    def test_update_job_helper(self, mock_get_session):
        """_update_job should update job attributes and commit."""
        from app.workers.tasks import _update_job

        job_id = str(uuid.uuid4())
        mock_session = MagicMock()
        mock_job = MagicMock()
        mock_session.query.return_value.filter.return_value.one.return_value = mock_job

        _update_job(mock_session, job_id, status="processing", progress_pct=50)

        assert mock_job.status == "processing"
        assert mock_job.progress_pct == 50
        mock_session.commit.assert_called_once()

    def test_get_output_extension_image(self):
        from app.workers.tasks import _get_output_extension

        assert _get_output_extension("image", "photo.jpg") == ".webp"
        assert _get_output_extension("image", "photo.png") == ".webp"

    def test_get_output_extension_video(self):
        from app.workers.tasks import _get_output_extension

        assert _get_output_extension("video", "clip.mp4") == ".mp4"
        assert _get_output_extension("video", "clip.webm") == ".mp4"
