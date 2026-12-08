import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_secret, encrypt_secret
from app.models.email import EmailCategory


@pytest.mark.asyncio
async def test_health_endpoint(client: AsyncClient):
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["database"] == "connected"
    assert "microsoft_graph" not in data["integrations"]
    assert data["integrations"]["gmail"]["mode"] in ("live", "not_configured")
    assert data["integrations"]["google_calendar"]["mode"] in ("live", "not_configured")
    assert data["integrations"]["ai_provider"]["provider"] == "mock"


@pytest.mark.asyncio
async def test_seeded_11_categories(db_session: AsyncSession):
    cats = (await db_session.scalars(select(EmailCategory))).all()
    assert len(cats) == 11


@pytest.mark.asyncio
async def test_login_and_me(client: AsyncClient, ceo_token: str):
    me_resp = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {ceo_token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "ceo@aicraise.org"
    assert me_resp.json()["role"] == "ceo"


@pytest.mark.asyncio
async def test_rbac_blocks_viewer_from_creating_user(client: AsyncClient, ceo_token: str):
    # CEO creates a viewer
    create_resp = await client.post(
        "/api/v1/auth/users",
        headers={"Authorization": f"Bearer {ceo_token}"},
        json={
            "email": "viewer@aicraise.org",
            "full_name": "Viewer User",
            "password": "ViewerPass!2026",
            "role": "viewer",
        },
    )
    assert create_resp.status_code == 201

    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "viewer@aicraise.org", "password": "ViewerPass!2026"},
    )
    viewer_token = login_resp.json()["access_token"]

    forbidden_resp = await client.post(
        "/api/v1/auth/users",
        headers={"Authorization": f"Bearer {viewer_token}"},
        json={
            "email": "another@aicraise.org",
            "full_name": "Another",
            "password": "Password!2026",
            "role": "viewer",
        },
    )
    assert forbidden_resp.status_code == 403


def test_fernet_encryption_roundtrip():
    secret = "oauth-refresh-token-xyz-123"
    encrypted = encrypt_secret(secret)
    assert encrypted != secret
    assert decrypt_secret(encrypted) == secret


@pytest.mark.asyncio
async def test_setup_locked_when_admin_exists(client: AsyncClient):
    st = await client.get("/api/v1/auth/setup-status")
    assert st.status_code == 200
    assert st.json()["setup_required"] is False

    locked = await client.post(
        "/api/v1/auth/setup",
        json={
            "email": "attacker@example.com",
            "full_name": "Attacker",
            "password": "StrongPassword!2026",
        },
    )
    assert locked.status_code == 403
