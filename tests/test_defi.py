import httpx
import pytest
from fastapi.testclient import TestClient

from app.services import defi_service as defi_module
from app.main import app
from app.services.defi_service import DeFiService


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_yields_filter_by_chain_and_keep_the_largest(monkeypatch):
    pools = [{"pool": str(i), "chain": "Ethereum", "tvlUsd": i} for i in range(150)]
    pools.append({"pool": "small", "chain": "Base", "tvlUsd": None, "apyPct7D": 2})
    requests = []

    def answer(request):
        requests.append(str(request.url))
        return httpx.Response(200, json={"data": pools})

    monkeypatch.setattr(defi_module, "http_client", httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(defi_module, "yields_cache", {})
    service = DeFiService()
    assert [p["pool"] for p in await service.get_yields(limit=2)] == ["149", "148"]
    assert (await service.get_yields(chain="base"))[0]["apyPct7d"] == 2
    assert len(await service.get_yields(limit=100)) == 100
    assert requests == ["https://yields.llama.fi/pools"]


@pytest.mark.parametrize("path", ["protocols", "protocols/aave", "yields", "stablecoins"])
def test_defi_is_paused_without_calling_the_provider(monkeypatch, path):
    monkeypatch.setattr(defi_module, "http_client", None)
    client = TestClient(app)
    assert client.get(f"/v1/defi/{path}").status_code == 503
    assert "/defi/" not in client.get("/openapi.json").text
