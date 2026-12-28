import pytest

from app.services import news_service as news_module
from app.services.news_service import news_service


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def requested(monkeypatch):
    urls = []

    async def get(url):
        urls.append(url)
        raise RuntimeError("no network in tests")

    monkeypatch.setattr(news_module, "cache", {})
    monkeypatch.setattr(news_module.http_client, "get", get)
    return urls


@pytest.mark.anyio
async def test_only_known_sources_are_fetched(requested):
    result = await news_service.get_crypto_news(source="http://169.254.169.254/latest/meta-data")
    assert "not supported" in result["error"]
    assert requested == []


@pytest.mark.anyio
async def test_a_source_is_chosen_by_name(requested):
    await news_service.get_crypto_news(source="cointelegraph")
    assert requested == ["https://cointelegraph.com/rss"]
