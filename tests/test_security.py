import pytest
from httpx import ASGITransport, AsyncClient

from app.api.v1 import admin_publish
from app.config import settings
from app.main import app

ADMIN = {"X-Admin-Key": "admin-test"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    from app.middleware import api_key

    monkeypatch.setattr(settings, "ADMIN_API_KEY", "admin-test")
    monkeypatch.setattr(api_key, "KEYS_FILE", tmp_path / "keys.json")


@pytest.fixture
def client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


ADMIN_ROUTES = [
    ("GET", "/v1/admin/keys"),
    ("POST", "/v1/admin/keys"),
    ("DELETE", "/v1/admin/keys/x"),
    ("GET", "/v1/admin/publish-devto"),
    ("POST", "/v1/admin/publish-devto"),
]


@pytest.mark.anyio
@pytest.mark.parametrize("method,path", ADMIN_ROUTES)
async def test_admin_rejects_bad_credentials(client, monkeypatch, method, path):
    async def must_not_publish():
        raise AssertionError("published without authorization")

    monkeypatch.setattr(admin_publish, "devto_publish", must_not_publish)
    assert (await client.request(method, path, json={})).status_code == 401
    assert (await client.request(method, path, json={}, headers={"X-Admin-Key": "ñ".encode()})).status_code == 401
    monkeypatch.setattr(settings, "ADMIN_API_KEY", "")
    assert (await client.request(method, path, json={}, headers={"X-Admin-Key": ""})).status_code == 503


@pytest.mark.anyio
async def test_admin_accepts_valid_key(client):
    created = await client.post("/v1/admin/keys", json={"label": "t"}, headers=ADMIN)
    assert created.status_code == 200
    assert len((await client.get("/v1/admin/keys", headers=ADMIN)).json()) == 1


@pytest.mark.anyio
async def test_admin_is_not_advertised(client):
    assert "/admin" not in (await client.get("/openapi.json")).text
    assert "/admin" not in (await client.get("/")).text
