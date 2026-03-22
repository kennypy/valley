"""Tests for organization admin console endpoints."""

import uuid
from datetime import datetime, timezone

import pytest

from app.models import Organization, OrganizationMembership, User
from app.schemas import (
    AddMemberRequest,
    OrgMemberListResponse,
    OrgMemberResponse,
    OrganizationResponse,
    UpdateMemberRoleRequest,
)


class TestOrganizationSchemas:
    def test_organization_response(self):
        resp = OrganizationResponse(
            id=uuid.uuid4(),
            name="Test Org",
            created_at=datetime.now(timezone.utc),
        )
        assert resp.name == "Test Org"

    def test_org_member_response(self):
        resp = OrgMemberResponse(
            user_id=uuid.uuid4(),
            email="member@example.com",
            role="member",
            joined_at=datetime.now(timezone.utc),
        )
        assert resp.role == "member"

    def test_org_member_list_response(self):
        member = OrgMemberResponse(
            user_id=uuid.uuid4(),
            email="m@example.com",
            role="admin",
            joined_at=datetime.now(timezone.utc),
        )
        resp = OrgMemberListResponse(members=[member], total=1)
        assert resp.total == 1

    def test_add_member_request_default_role(self):
        req = AddMemberRequest(email="user@example.com")
        assert req.role == "member"

    def test_add_member_request_admin_role(self):
        req = AddMemberRequest(email="user@example.com", role="admin")
        assert req.role == "admin"

    def test_add_member_request_invalid_role(self):
        with pytest.raises(Exception):
            AddMemberRequest(email="user@example.com", role="superadmin")

    def test_update_member_role_request(self):
        req = UpdateMemberRoleRequest(role="admin")
        assert req.role == "admin"

    def test_update_member_role_invalid(self):
        with pytest.raises(Exception):
            UpdateMemberRoleRequest(role="owner")


class TestOrganizationModel:
    def test_organization_fields(self):
        """Verify Organization model has expected columns."""
        from sqlalchemy import inspect

        mapper = inspect(Organization)
        columns = {c.key for c in mapper.column_attrs}
        assert "id" in columns
        assert "name" in columns
        assert "created_at" in columns

    def test_membership_fields(self):
        """Verify OrganizationMembership model has expected columns."""
        from sqlalchemy import inspect

        mapper = inspect(OrganizationMembership)
        columns = {c.key for c in mapper.column_attrs}
        assert "id" in columns
        assert "user_id" in columns
        assert "organization_id" in columns
        assert "role" in columns
        assert "created_at" in columns

    def test_user_account_type_field(self):
        """Verify User model has account_type column."""
        from sqlalchemy import inspect

        mapper = inspect(User)
        columns = {c.key for c in mapper.column_attrs}
        assert "account_type" in columns


class TestOrgEndpointRouting:
    """Test that org endpoints are registered and return expected status codes.

    These tests verify routing only — they use mocked auth but the org
    endpoints still need DB access for membership checks, so we expect
    500 (no DB) rather than 404/405 (route not found).
    """

    def test_add_member_validates_body(self, client):
        """POST /api/orgs/{id}/members validates request body."""
        org_id = uuid.uuid4()
        # Missing email field
        response = client.post(
            f"/api/orgs/{org_id}/members",
            json={"role": "member"},
        )
        assert response.status_code == 422

    def test_add_member_invalid_role(self, client):
        """POST /api/orgs/{id}/members rejects invalid roles."""
        org_id = uuid.uuid4()
        response = client.post(
            f"/api/orgs/{org_id}/members",
            json={"email": "user@example.com", "role": "superadmin"},
        )
        assert response.status_code == 422

    def test_update_member_invalid_role(self, client):
        """PUT /api/orgs/{id}/members/{uid} rejects invalid roles."""
        org_id = uuid.uuid4()
        user_id = uuid.uuid4()
        response = client.put(
            f"/api/orgs/{org_id}/members/{user_id}",
            json={"role": "owner"},
        )
        assert response.status_code == 422
