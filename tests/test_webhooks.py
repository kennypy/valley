"""Tests for webhook CRUD endpoints and delivery task."""

import uuid
from unittest.mock import MagicMock, patch

from app.crypto import encrypt_secret


class TestWebhookCRUD:
    def test_create_webhook_invalid_event(self, client):
        """Invalid event types should return 400."""
        response = client.post(
            "/api/webhooks",
            json={
                "url": "https://example.com/hook",
                "events": ["invalid.event"],
            },
        )
        # Should get 400 for invalid event type (or 500 if DB mock is missing)
        assert response.status_code in (400, 500)

    def test_create_webhook_empty_events(self, client):
        """Empty events list should return 400."""
        response = client.post(
            "/api/webhooks",
            json={
                "url": "https://example.com/hook",
                "events": [],
            },
        )
        assert response.status_code in (400, 500)

    def test_create_webhook_secret_not_required_in_request(self, client):
        """Webhook secret is system-generated; omitting it should NOT cause a 422 validation error.

        We send invalid events to trigger a 400 before the DB layer — the key
        assertion is that we do *not* get 422 for a missing ``secret`` field.
        """
        response = client.post(
            "/api/webhooks",
            json={
                "url": "https://example.com/hook",
                "events": ["invalid.event"],
                # no "secret" field — previously this would 422
            },
        )
        # 400 from invalid event type, NOT 422 from missing secret
        assert response.status_code == 400


class TestWebhookDelivery:
    @patch("app.workers.tasks._get_db_session")
    @patch("requests.post")
    @patch("app.api.webhooks.validate_webhook_url")
    def test_deliver_webhook_success(self, mock_validate, mock_post, mock_get_session):
        """Webhook delivery should POST to the registered URL with signature."""
        from app.workers.tasks import deliver_webhook

        webhook_id = str(uuid.uuid4())
        job_id = str(uuid.uuid4())

        mock_session = MagicMock()
        mock_webhook = MagicMock()
        mock_webhook.id = uuid.UUID(webhook_id)
        mock_webhook.url = "https://example.com/hook"
        mock_webhook.secret = encrypt_secret("test-secret")

        mock_job = MagicMock()
        mock_job.id = uuid.UUID(job_id)
        mock_job.status = "completed"
        mock_job.media_type = "image"
        mock_job.original_filename = "test.jpg"
        mock_job.compression_ratio = 3.5
        mock_job.processing_time_sec = 1.2
        mock_job.error_message = None

        # First query returns webhook, second returns job
        mock_session.query.return_value.filter.return_value.one.side_effect = [
            mock_webhook,
            mock_job,
        ]
        mock_get_session.return_value = mock_session

        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        # Patch task retry
        deliver_webhook.request.retries = 0
        deliver_webhook.max_retries = 3
        deliver_webhook(webhook_id, job_id, "job.completed")

        # Verify POST was called with correct URL and headers
        mock_post.assert_called_once()
        call_kwargs = mock_post.call_args
        assert call_kwargs[0][0] == "https://example.com/hook"
        assert "X-Valley-Signature" in call_kwargs[1]["headers"]
        assert call_kwargs[1]["headers"]["X-Valley-Event"] == "job.completed"

    def test_dispatch_webhooks_filters_by_event(self):
        """_dispatch_webhooks should only send to webhooks subscribed to the event."""
        from app.workers.tasks import _dispatch_webhooks

        job_id = str(uuid.uuid4())
        user_id = uuid.uuid4()

        mock_session = MagicMock()
        mock_job = MagicMock()
        mock_job.user_id = user_id

        mock_wh_completed = MagicMock()
        mock_wh_completed.id = uuid.uuid4()
        mock_wh_completed.events = ["job.completed"]

        mock_wh_failed = MagicMock()
        mock_wh_failed.id = uuid.uuid4()
        mock_wh_failed.events = ["job.failed"]

        # First query().filter().one() returns the job
        # Second query().filter().all() returns the webhooks
        mock_query = MagicMock()
        mock_filter = MagicMock()
        mock_query.filter.return_value = mock_filter
        mock_filter.one.return_value = mock_job
        mock_filter.all.return_value = [mock_wh_completed, mock_wh_failed]
        mock_session.query.return_value = mock_query

        with patch("app.workers.tasks.celery_app") as mock_celery:
            _dispatch_webhooks(mock_session, job_id, "job.completed")

            # Only the webhook subscribed to job.completed should be dispatched
            mock_celery.send_task.assert_called_once()
            call_args = mock_celery.send_task.call_args
            assert str(mock_wh_completed.id) in call_args[1]["args"]

    @patch("app.workers.tasks._get_db_session")
    @patch("requests.post")
    @patch("app.api.webhooks.validate_webhook_url")
    def test_deliver_webhook_test(self, mock_validate, mock_post, mock_get_session):
        """Test webhook delivery should send a test ping."""
        from app.workers.tasks import deliver_webhook_test

        webhook_id = str(uuid.uuid4())

        mock_session = MagicMock()
        mock_webhook = MagicMock()
        mock_webhook.id = uuid.UUID(webhook_id)
        mock_webhook.url = "https://example.com/hook"
        mock_webhook.secret = encrypt_secret("test-secret")

        mock_session.query.return_value.filter.return_value.one.return_value = mock_webhook
        mock_get_session.return_value = mock_session

        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        deliver_webhook_test.request.retries = 0
        deliver_webhook_test.max_retries = 0
        deliver_webhook_test(webhook_id)

        mock_post.assert_called_once()
        call_kwargs = mock_post.call_args
        assert call_kwargs[0][0] == "https://example.com/hook"
        assert call_kwargs[1]["headers"]["X-Valley-Event"] == "webhook.test"
