import asyncio
import logging
import math
import time
from bisect import bisect_right
from datetime import datetime, timedelta, timezone

import httpx
from cachetools import TTLCache
from app.config import settings

cache = TTLCache(maxsize=500, ttl=300)
quotes_cache = TTLCache(maxsize=5000, ttl=300)
daily_cache = TTLCache(maxsize=500, ttl=3600)
directory_cache = TTLCache(maxsize=1, ttl=86400)
stale_cache: dict = {}
http_client = httpx.AsyncClient(timeout=15)
logger = logging.getLogger(__name__)

# CoinLore authorised this use on condition that every record carries the credit.
CREDIT = {"source": "CoinLore", "source_url": "https://www.coinlore.com"}

ECB_NOTE = "Converted from US dollars with the daily reference rates of the European Central Bank, free at ecb.europa.eu"

# CoinLore asks for about one request per second; short bursts are fine.
SECONDS_PER_REQUEST = 1.0
BURST = 5
PAGE_SIZE = 100

# IDs that customers already use and that differ from CoinLore's own.
ID_ALIASES = {
    "avalanche-2": "avalanche",
    "binancecoin": "binance-coin",
    "blockstack": "stacks",
    "compound-governance-token": "compound",
    "conflux-token": "conflux-network",
    "dogwifcoin": "dogwifhat",
    "elrond-erd-2": "elrond-egold",
    "fetch-ai": "fetch",
    "flare-networks": "flare",
    "havven": "synthetix-network-token",
    "internet-computer": "dfinity",
    "leo-token": "unus-sed-leo",
    "pancakeswap-token": "pancakeswap",
    "pi-network": "pi",
    "render-token": "render",
    "sei-network": "sei",
    "sonic-3": "sonic-prev-ftm",
    "starknet": "starknet-token",
    "the-open-network": "toncoin",
    "true-usd": "trueusd",
    "xrp-xrp": "ripple",
}

# Below this rank a symbol often belongs to an unrelated coin (e.g. JUP is not Solana's Jupiter).
MAX_RANK_FOR_SYMBOL = 1000


class UnsupportedCurrency(ValueError):
    pass


def _number(value) -> float | None:
    """CoinLore sends numbers as strings, and null when it does not know them."""
    return None if value is None else float(value)


def _round_price(price: float) -> float:
    return round(price, 2 if price >= 1 else 10)


class MarketService:

    def __init__(self):
        self._next_slot = 0.0
        self._directory_lock = asyncio.Lock()

    async def _wait_for_slot(self):
        now = time.monotonic()
        self._next_slot = max(self._next_slot, now - BURST * SECONDS_PER_REQUEST) + SECONDS_PER_REQUEST
        if self._next_slot > now:
            await asyncio.sleep(self._next_slot - now)

    async def _coinlore(self, path: str, **params) -> dict:
        """Call CoinLore, retrying once if it is busy."""
        for last_try in (False, True):
            await self._wait_for_slot()
            try:
                resp = await http_client.get(f"{settings.COINLORE_BASE_URL}/{path}/", params=params)
                if resp.status_code == 400 and "currency" in params:
                    raise UnsupportedCurrency(params["currency"])
                resp.raise_for_status()
                return resp.json()
            except (httpx.HTTPError, ValueError) as e:
                status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
                rejected = isinstance(e, UnsupportedCurrency) or (status and status < 500 and status != 429)
                if last_try or rejected:
                    logger.warning(f"CoinLore {path} failed: {e!r}")
                    raise

    @staticmethod
    def _save(key: str, result):
        cache[key] = result
        stale_cache[key] = result
        return result

    async def _directory(self) -> tuple[dict, dict]:
        """CoinLore's numeric IDs by slug and by symbol, best-ranked coin first."""
        async with self._directory_lock:
            if "ids" not in directory_cache:
                by_slug, by_symbol = {}, {}
                coins = (await self._coinlore("assets"))["data"]
                for c in sorted(coins, key=lambda c: c["rank"]):
                    by_slug.setdefault(c["nameid"], c["id"])
                    if c["rank"] <= MAX_RANK_FOR_SYMBOL:
                        by_symbol.setdefault(c["symbol"].lower(), c["id"])
                directory_cache["ids"] = by_slug, by_symbol
            return directory_cache["ids"]

    async def _find_id(self, requested: str) -> str | None:
        """CoinLore ID for a slug, a symbol or an ID in the older 'btc-bitcoin' format."""
        by_slug, by_symbol = await self._directory()
        wanted = requested.strip().lower()
        wanted = ID_ALIASES.get(wanted, wanted)
        if wanted in by_slug:
            return by_slug[wanted]
        symbol, _, slug = wanted.partition("-")
        if slug and slug in by_slug and by_symbol.get(symbol) == by_slug[slug]:
            return by_slug[slug]
        return by_symbol.get(wanted)

    @staticmethod
    def _to_quote(c: dict, currency: str, synced_at: str) -> dict:
        usd = currency == "usd"
        return {
            "id": c["nameid"],
            "symbol": c["symbol"],
            "name": c["name"],
            "current_price": _number(c["price_usd" if usd else "price"]),
            "market_cap": _number(c["market_cap_usd" if usd else "market_cap"]),
            "market_cap_rank": c["rank"],
            "total_volume": _number(c["volume_24h_usd" if usd else "volume_24h"]),
            "price_change_percentage_24h": _number(c["percent_change_24h"]),
            "price_change_percentage_7d": _number(c["percent_change_7d"]),
            "circulating_supply": _number(c["circulating_supply"]),
            "total_supply": _number(c["total_supply"]),
            "max_supply": _number(c["max_supply"]),
            "last_updated": synced_at,
            **CREDIT,
        }

    async def _load_quotes(self, path: str, currency: str, **params) -> list[dict]:
        if currency != "usd":
            params["currency"] = currency
        body = await self._coinlore(path, **params)
        quotes = []
        for c in body["data"]:
            quote = self._to_quote(c, currency, body["meta"]["synced_at"])
            quotes_cache[(c["id"], currency)] = quote
            quotes.append(quote)
        return quotes

    async def _quotes(self, ids: list[str], currency: str) -> dict[str, dict]:
        """Quotes by requested ID; coins that CoinLore does not list are left out."""
        currency = currency.lower()
        found = {}
        for requested in ids:
            coin = await self._find_id(requested)
            if coin:
                found[requested] = coin
        missing = list(dict.fromkeys(c for c in found.values() if (c, currency) not in quotes_cache))
        for i in range(0, len(missing), PAGE_SIZE):
            await self._load_quotes("ticker", currency, id=",".join(missing[i:i + PAGE_SIZE]))
        return {
            requested: {**quotes_cache[(coin, currency)], "id": requested}
            for requested, coin in found.items()
            if (coin, currency) in quotes_cache
        }

    async def get_top_coins(self, limit: int = 20, currency: str = "usd") -> list[dict]:
        currency = currency.lower()
        key = f"top_{limit}_{currency}"
        if key in cache:
            return cache[key]
        try:
            coins = []
            for start in range(0, limit, PAGE_SIZE):
                page_key = f"page_{start}_{currency}"
                if page_key not in cache:
                    cache[page_key] = await self._load_quotes("tickers", currency, start=start, limit=PAGE_SIZE)
                coins += cache[page_key]
            return self._save(key, coins[:limit])
        except UnsupportedCurrency:
            raise
        except Exception:
            return stale_cache.get(key, [])

    async def get_coin_detail(self, coin_id: str, currency: str = "usd") -> dict:
        currency = currency.lower()
        key = f"coin_{coin_id}_{currency}"
        if key in cache:
            return cache[key]
        try:
            quote = (await self._quotes([coin_id], currency)).get(coin_id)
            if not quote:
                return {"error": "not_found"}
            number = await self._find_id(coin_id)
        except UnsupportedCurrency:
            raise
        except Exception:
            return stale_cache.get(key, {"error": "unavailable"})
        info = await self._daily("coin/info", number)
        performance = await self._daily("performance", number)
        return self._save(key, {
            **quote,
            "description": "",
            "high_24h": None,
            "low_24h": None,
            "price_change_percentage_30d": performance.get("returns", {}).get("30d"),
            # CoinLore only knows the all-time high in dollars.
            "ath": _number(info.get("ath")) if currency == "usd" else None,
            "ath_change_percentage": performance.get("ath_drawdown_pct"),
            "ath_date": info.get("ath_date") or "",
        })

    async def _daily(self, path: str, number: str) -> dict:
        """Optional details that change once a day; without them the coin is still useful."""
        key = (path, number)
        if key not in daily_cache:
            try:
                body = await self._coinlore(path, id=number)
                daily_cache[key] = body.get("data", body)
            except Exception:
                return {}
        return daily_cache[key]

    async def get_global_data(self) -> dict:
        key = "global"
        if key in cache:
            return cache[key]
        try:
            d = (await self._coinlore("global"))["data"]
            return self._save(key, {
                "total_market_cap": {"usd": _number(d["total_mcap"])},
                "total_volume": {"usd": _number(d["total_volume"])},
                "market_cap_percentage": {"btc": _number(d["btc_d"]), "eth": _number(d["eth_d"])},
                "active_cryptocurrencies": d["coins_count"],
                "markets": d["active_markets"],
                "market_cap_change_percentage_24h_usd": _number(d["mcap_change"]),
                **CREDIT,
            })
        except Exception:
            return stale_cache.get(key, {})

    async def search_coins(self, query: str) -> list[dict]:
        key = f"search_{query.strip().lower()}"
        if key in cache:
            return cache[key]
        try:
            coins = (await self._coinlore("search", q=query))["data"]
            return self._save(key, [
                {
                    "id": c["nameid"],
                    "name": c["name"],
                    "symbol": c["symbol"],
                    "market_cap_rank": c["rank"],
                    **CREDIT,
                }
                for c in coins[:10]
            ])
        except Exception:
            return stale_cache.get(key, [])

    async def get_coins_bulk(self, ids: list[str], currency: str = "usd") -> list[dict]:
        key = f"bulk_{','.join(ids)}_{currency.lower()}"
        if key in cache:
            return cache[key]
        try:
            return self._save(key, list((await self._quotes(ids, currency)).values()))
        except UnsupportedCurrency:
            raise
        except Exception:
            return stale_cache.get(key, [])

    async def compare_coins(self, coin1: str, coin2: str, currency: str = "usd") -> dict:
        key = f"compare_{coin1}_{coin2}_{currency.lower()}"
        if key in cache:
            return cache[key]
        try:
            quotes = await self._quotes([coin1, coin2], currency)
        except UnsupportedCurrency:
            raise
        except Exception:
            return {"error": "Failed to compare coins. Try again later."}
        if coin1 not in quotes or coin2 not in quotes:
            return {"error": "One or both coins not found. Use IDs like 'bitcoin', 'ethereum'"}
        c1, c2 = quotes[coin1], quotes[coin2]
        result = {
            "coin1": self._to_comparison(c1),
            "coin2": self._to_comparison(c2),
            "comparison": {
                "price_ratio": round(
                    (c1.get("current_price", 0) or 0) / (c2.get("current_price", 1) or 1), 4
                ),
                "market_cap_diff": (c1.get("market_cap", 0) or 0) - (c2.get("market_cap", 0) or 0),
                "volume_ratio": round(
                    (c1.get("total_volume", 0) or 0) / (c2.get("total_volume", 1) or 1), 4
                ),
            },
        }
        cache[key] = result
        stale_cache[key] = result
        return result

    @staticmethod
    def _to_comparison(c: dict) -> dict:
        return {
            "id": c["id"],
            "name": c["name"],
            "symbol": c["symbol"],
            "current_price": c["current_price"],
            "market_cap": c["market_cap"],
            "market_cap_rank": c["market_cap_rank"],
            "total_volume": c["total_volume"],
            "price_change_24h": c["price_change_percentage_24h"],
            "price_change_7d": c["price_change_percentage_7d"],
            **CREDIT,
        }

    async def get_trending(self, currency: str = "usd") -> dict:
        """The coins that rose most in 24 hours: CoinLore does not know which are searched most."""
        currency = currency.lower()
        key = f"trending_{currency}"
        if key in cache:
            return cache[key]
        try:
            winners = (await self._coinlore("movers", sort="24h"))["data"]["winners"]
            quotes = {q["id"]: q for q in await self._load_quotes(
                "ticker", currency, id=",".join(c["id"] for c in winners)
            )}
            return self._save(key, {
                "currency": currency,
                "trending": [
                    {
                        "id": c["nameid"],
                        "name": c["name"],
                        "symbol": c["symbol"],
                        "market_cap_rank": c["rank"],
                        "current_price": quotes[c["nameid"]]["current_price"],
                        "price_btc": _number(c["price_btc"]),
                        "price_change_percentage_24h": _number(c["percent_change_24h"]),
                        "total_volume": quotes[c["nameid"]]["total_volume"],
                        "score": position,
                        **CREDIT,
                    }
                    for position, c in enumerate(winners)
                    if c["nameid"] in quotes
                ],
            })
        except UnsupportedCurrency:
            raise
        except Exception:
            return stale_cache.get(key, {"trending": []})

    async def _daily_rates(self, currency: str, days: int) -> tuple[list[str], list[float]]:
        """ECB reference rates per dollar: the dates that have one, in order, and their rates."""
        key = ("rates", currency, days)
        if key not in daily_cache:
            # A few days more, so that a history starting on a weekend or holiday has a rate.
            start = datetime.now(timezone.utc).date() - timedelta(days=days + 10)
            resp = await http_client.get(
                f"{settings.ECB_RATES_BASE_URL}/{start}..", params={"base": "USD", "symbols": currency.upper()}
            )
            if resp.status_code == 404:
                raise UnsupportedCurrency(currency)
            resp.raise_for_status()
            rates = sorted(resp.json()["rates"].items())
            daily_cache[key] = [day for day, _ in rates], [rate[currency.upper()] for _, rate in rates]
        return daily_cache[key]

    async def _convert(self, candles: list[tuple], currency: str, days: int) -> list[tuple]:
        """Dollars to another currency with the rate of each day, or the last one before it."""
        dates, rates = await self._daily_rates(currency, days)
        converted = []
        for timestamp, close, volume in candles:
            day = datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()
            rate = rates[max(bisect_right(dates, day) - 1, 0)]
            converted.append((timestamp, close * rate, None if volume is None else volume * rate))
        return converted

    async def get_price_history(self, coin_id: str, days: int = 30, currency: str = "usd") -> dict:
        """Daily closes ending with the current price. CoinLore only keeps them in dollars."""
        currency = currency.lower()
        key = f"history_{coin_id}_{days}_{currency}"
        if key in cache:
            return cache[key]
        try:
            quote = (await self._quotes([coin_id], currency)).get(coin_id)
            if not quote:
                return {"error": "Coin not found. Try coin_id like 'bitcoin' or 'ethereum'."}
            candles = await self._candles(await self._find_id(coin_id), days)
            if currency != "usd":
                candles = await self._convert(candles, currency, days)
        except UnsupportedCurrency:
            raise
        except Exception:
            return stale_cache.get(key, {"error": "Price history is temporarily unavailable."})

        prices = [{"timestamp": t, "price": close} for t, close, _ in candles]
        volumes = [{"timestamp": t, "volume": volume} for t, _, volume in candles if volume is not None]
        if quote["current_price"]:
            now = int(time.time())
            prices.append({"timestamp": now, "price": quote["current_price"]})
            volumes.append({"timestamp": now, "volume": quote["total_volume"]})
        values = [p["price"] for p in prices]
        return self._save(key, {
            "coin_id": coin_id,
            "currency": currency,
            "days": days,
            **CREDIT,
            **({} if currency == "usd" else {"exchange_rates": ECB_NOTE}),
            "prices": prices,
            "market_caps": [],
            "volumes": volumes,
            "summary": {
                "start_price": _round_price(values[0]),
                "end_price": _round_price(values[-1]),
                "high": _round_price(max(values)),
                "low": _round_price(min(values)),
                "change_pct": round((values[-1] - values[0]) / values[0] * 100, 2) if values[0] else 0,
            } if values else {},
        })

    async def _candles(self, number: str, days: int) -> list[tuple[int, float, float | None]]:
        """(timestamp, close, volume) of each complete day, oldest first."""
        key = ("ohlcv", number, days)
        if key not in daily_cache:
            body = await self._coinlore("coin/ohlcv", coin=number, limit=days)
            daily_cache[key] = [
                (int(datetime.fromisoformat(c["time"]).timestamp()), float(c["close"]), _number(c["volume"]))
                for c in reversed(body["data"])
                if c["close"] is not None
            ]
        return daily_cache[key]

    async def get_correlation(self, coin_ids: list[str], days: int = 30) -> dict:
        key = f"corr_{','.join(sorted(coin_ids))}_{days}"
        if key in cache:
            return cache[key]

        all_series: dict[str, list[float]] = {}
        sources = dict(CREDIT)

        for cid in coin_ids:
            if cid.lower() in ("s&p500", "sp500", "spy", "^gspc"):
                all_series[cid] = await self._fetch_sp500_prices(days)
                sources["source"] = "CoinLore (crypto), Yahoo Finance (S&P 500)"
            else:
                history = await self.get_price_history(cid, days)
                all_series[cid] = [p["price"] for p in history.get("prices", [])]

        min_len = min((len(v) for v in all_series.values()), default=0)
        if min_len < 3:
            return {"error": "Not enough data points to compute correlation", "series_lengths": {k: len(v) for k, v in all_series.items()}}

        returns: dict[str, list[float]] = {}
        for cid, prices in all_series.items():
            trimmed = prices[:min_len]
            r = [(trimmed[i] - trimmed[i - 1]) / trimmed[i - 1] for i in range(1, len(trimmed)) if trimmed[i - 1] != 0]
            returns[cid] = r

        n = min(len(v) for v in returns.values())
        matrix: dict[str, dict[str, float]] = {}
        for a in coin_ids:
            matrix[a] = {}
            for b in coin_ids:
                if a == b:
                    matrix[a][b] = 1.0
                elif b in matrix and a in matrix.get(b, {}):
                    matrix[a][b] = matrix[b][a]
                else:
                    matrix[a][b] = round(self._pearson(returns[a][:n], returns[b][:n]), 4)

        avg_returns = {}
        for cid in coin_ids:
            r = returns[cid][:n]
            avg_returns[cid] = round(sum(r) / len(r) * 100, 4) if r else 0

        result = {
            "days": days,
            "assets": coin_ids,
            "data_points": n,
            "correlation_matrix": matrix,
            "avg_daily_return_pct": avg_returns,
            **sources,
        }
        cache[key] = result
        stale_cache[key] = result
        return result

    async def _fetch_sp500_prices(self, days: int) -> list[float]:
        try:
            period2 = int(time.time())
            period1 = period2 - (days * 86400)
            resp = await http_client.get(
                "https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC",
                params={"period1": period1, "period2": period2, "interval": "1d"},
                headers={"User-Agent": "Mozilla/5.0"},
            )
            resp.raise_for_status()
            data = resp.json()
            return data["chart"]["result"][0]["indicators"]["quote"][0]["close"]
        except Exception:
            return []

    @staticmethod
    def _pearson(x: list[float], y: list[float]) -> float:
        n = len(x)
        if n < 2:
            return 0.0
        mx = sum(x) / n
        my = sum(y) / n
        num = sum((x[i] - mx) * (y[i] - my) for i in range(n))
        dx = math.sqrt(sum((xi - mx) ** 2 for xi in x))
        dy = math.sqrt(sum((yi - my) ** 2 for yi in y))
        if dx == 0 or dy == 0:
            return 0.0
        return num / (dx * dy)


market_service = MarketService()
