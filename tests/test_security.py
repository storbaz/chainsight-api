import pytest
from httpx import ASGITransport, AsyncClient

from app.api.v1 import admin_publish
from app.config import settings
from app.main import app
from app.services import alert_service as alerts_module

ADMIN = {"X-Admin-Key": "admin-test"}
PUBLIC_URL = "https://8.8.8.8/hook"


def rapidapi(user, secret="proxy-test"):
    return {"X-RapidAPI-Proxy-Secret": secret, "X-RapidAPI-User": user}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    from app.middleware import api_key

    monkeypatch.setattr(settings, "ADMIN_API_KEY", "admin-test")
    monkeypatch.setattr(settings, "RAPIDAPI_PROXY_SECRET", "proxy-test")
    monkeypatch.setattr(alerts_module, "ALERTS_FILE", tmp_path / "alerts.json")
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


@pytest.mark.anyio
async def test_alerts_require_rapidapi_proxy(client, monkeypatch):
    path = "/v1/alerts/webhook"
    assert (await client.get(path)).status_code == 403
    assert (await client.get(path, headers=rapidapi("alice", "wrong"))).status_code == 403
    assert (await client.get(path, headers={"X-RapidAPI-User": "alice"})).status_code == 403
    monkeypatch.setattr(settings, "RAPIDAPI_PROXY_SECRET", "")
    assert (await client.get(path, headers=rapidapi("alice", ""))).status_code == 503


@pytest.mark.anyio
async def test_alerts_are_isolated_per_user(client):
    path = "/v1/alerts/webhook"
    alice, bob = rapidapi("alice"), rapidapi("bob")
    alert = (await client.post(path, json={"webhook_url": PUBLIC_URL}, headers=alice)).json()
    assert "owner" not in alert

    assert (await client.get(path, headers=bob)).json() == []
    assert (await client.delete(f"{path}/{alert['id']}", headers=bob)).status_code == 404
    assert (await client.patch(f"{path}/{alert['id']}/toggle", headers=bob)).status_code == 404

    assert [a["id"] for a in (await client.get(path, headers=alice)).json()] == [alert["id"]]
    assert (await client.patch(f"{path}/{alert['id']}/toggle", headers=alice)).json()["active"] is False
    assert (await client.delete(f"{path}/{alert['id']}", headers=alice)).status_code == 200


@pytest.mark.anyio
async def test_alert_ids_are_not_reused_after_delete(client):
    path, alice = "/v1/alerts/webhook", rapidapi("alice")
    ids = [(await client.post(path, json={"webhook_url": PUBLIC_URL}, headers=alice)).json()["id"] for _ in range(2)]
    await client.delete(f"{path}/{ids[0]}", headers=alice)
    new = (await client.post(path, json={"webhook_url": PUBLIC_URL}, headers=alice)).json()["id"]
    assert new not in ids


@pytest.mark.anyio
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost:8000/", "http://169.254.169.254/latest/meta-data",
    "http://10.0.0.1/", "http://[::1]/", "http://[::ffff:127.0.0.1]/", "ftp://8.8.8.8/",
    "httpfoo", "http://", "http://8.8.8.8:99999/",
])
async def test_alerts_reject_internal_urls(client, url):
    resp = await client.post("/v1/alerts/webhook", json={"webhook_url": url}, headers=rapidapi("alice"))
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_trigger_rechecks_url_and_still_delivers(monkeypatch):
    sent = []

    class FakeClient:
        async def post(self, url, **kwargs):
            sent.append(url)
            return type("R", (), {"status_code": 200})()

    monkeypatch.setattr(alerts_module, "http_client", FakeClient())
    base = {"id": "a", "active": True, "alert_type": "whale_transfer", "threshold": 1}
    await alerts_module.alert_service.check_and_trigger(
        [{"value": 5}],
        [{**base, "webhook_url": "http://127.0.0.1/"}, {**base, "webhook_url": PUBLIC_URL}],
    )
    assert sent == [PUBLIC_URL]
