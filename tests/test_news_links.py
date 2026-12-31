import os

import httpx
import pytest

from app.services import news_service as news

FEED = """<rss><channel>
<item><title>&lt;img src=x onerror=alert(1)&gt; Bad</title><link>javascript:alert(1)</link><enclosure type="image/png" url="data:x"/></item>
<item><title>Good</title><link>https://example.com/a</link></item>
</channel></rss>"""


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_only_web_links_are_returned(monkeypatch):
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=FEED))
    monkeypatch.setattr(news, "http_client", httpx.AsyncClient(transport=transport))
    news.cache.clear()
    result = await news.news_service.get_crypto_news(source="coindesk")
    news.cache.clear()
    assert [(a["url"], a["image"]) for a in result["articles"]] == [("", ""), ("https://example.com/a", "")]


def test_the_bot_escapes_headlines(monkeypatch):
    pytest.importorskip("telegram")
    monkeypatch.setitem(os.environ, "TELEGRAM_TOKEN", "1:test")
    from integrations.telegram_bot import news_lines

    text = "\n".join(news_lines([
        {"title": "BTC < 100k & <b>up", "url": 'https://example.com/?a=1&b="x"', "source": "CoinDesk"},
        {"title": "Without link", "url": "", "source": "CoinDesk"},
    ]))
    assert '<a href="https://example.com/?a=1&amp;b=&quot;x&quot;">BTC &lt; 100k &amp; &lt;b&gt;up</a>' in text
    assert "• Without link" in text
