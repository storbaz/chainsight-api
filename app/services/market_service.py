import asyncio
import logging
import math
import time
import httpx
from cachetools import TTLCache
from app.config import settings

cache = TTLCache(maxsize=100, ttl=300)
stale_cache: dict = {}
http_client = httpx.AsyncClient(timeout=15)
logger = logging.getLogger(__name__)

# CoinGecko often rejects Render's shared IP. Going straight to the backup for a
# while is much faster than retrying on every request.
COINGECKO_COOLDOWN = 60

# No key and no monthly quota, unlike CoinPaprika, whose quota is counted per IP.
COINLORE_URL = "https://api.coinlore.net/api/v2"


# CoinGecko IDs whose CoinPaprika ID cannot be derived from the coin name.
PAPRIKA_ALIASES = {"ripple": "xrp-xrp", "avalanche-2": "avax-avalanche"}


def _find_ticker(coins: list[dict], requested: str) -> dict | None:
    """Find a CoinGecko ID or symbol in CoinPaprika tickers, whose IDs look like 'btc-bitcoin'."""
    wanted = requested.lower()
    alias = PAPRIKA_ALIASES.get(wanted, wanted)
    for c in coins:
        if c.get("id", "").lower() == alias:
            return c
    compact = wanted.replace("-", "")
    for c in coins:
        if c.get("id", "").lower().partition("-")[2].replace("-", "") == compact:
            return c
    for c in coins:
        if c.get("symbol", "").lower() == wanted:
            return c
    return None


def _number(value) -> float | None:
    return float(value) if value not in (None, "") else None


class MarketService:

    def __init__(self):
        self._coingecko_blocked_until = 0.0

    async def _fetch_with_retry(
        self, url: str, params: dict, retries: int = 3, has_backup: bool = True
    ) -> dict:
        for attempt in range(retries):
            if has_backup and time.monotonic() < self._coingecko_blocked_until:
                raise RuntimeError("CoinGecko is rate limiting us")
            try:
                resp = await http_client.get(url, params=params)
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                status = e.response.status_code
                if status in (403, 429):
                    logger.warning(f"CoinGecko answered {status}, using backups for {COINGECKO_COOLDOWN}s")
                    self._coingecko_blocked_until = time.monotonic() + COINGECKO_COOLDOWN
                retry = status >= 500 or (status == 429 and not has_backup)
                if not retry or attempt == retries - 1:
                    raise
            except (httpx.HTTPError, ValueError):
                if attempt == retries - 1:
                    raise
            await asyncio.sleep(attempt + 1)

    async def _fetch_backup_top(self, limit: int, currency: str) -> list[dict]:
        quotes = currency.upper()
        return [
            {
                "id": c.get("id", ""),
                "symbol": c.get("symbol", ""),
                "name": c.get("name", ""),
                "current_price": c["quotes"][quotes].get("price", 0),
                "market_cap": c["quotes"][quotes].get("market_cap", 0),
                "market_cap_rank": c.get("rank", 0),
                "total_volume": c["quotes"][quotes].get("volume_24h", 0),
                "price_change_percentage_24h": c["quotes"][quotes].get("percent_change_24h", 0),
                "price_change_percentage_7d": c["quotes"][quotes].get("percent_change_7d", 0),
            }
            for c in (await self._fetch_backup_tickers(currency))[:limit]
        ]

    async def get_top_coins(self, limit: int = 20, currency: str = "usd") -> list[dict]:
        key = f"top_{limit}_{currency}"
        if key in cache:
            return cache[key]
        try:
            data = await self._fetch_with_retry(
                f"{settings.COINGECKO_BASE_URL}/coins/markets",
                params={
                    "vs_currency": currency,
                    "order": "market_cap_desc",
                    "per_page": limit,
                    "page": 1,
                    "sparkline": "false",
                    "price_change_percentage": "7d",
                },
            )
            cache[key] = data
            stale_cache[key] = data
            return data
        except Exception:
            pass
        try:
            data = await self._fetch_backup_top(limit, currency)
            cache[key] = data
            stale_cache[key] = data
            return data
        except Exception:
            return stale_cache.get(key, [])

    async def get_coin_detail(self, coin_id: str, currency: str = "usd") -> dict:
        key = f"coin_{coin_id}_{currency}"
        if key in cache:
            return cache[key]
        try:
            data = await self._fetch_with_retry(
                f"{settings.COINGECKO_BASE_URL}/coins/{coin_id}",
                params={
                    "localization": "false",
                    "tickers": "false",
                    "market_data": "true",
                    "community_data": "false",
                    "developer_data": "false",
                    "sparkline": "false",
                },
            )
            md = data.get("market_data", {})
            result = {
                "id": data.get("id"),
                "symbol": data.get("symbol"),
                "name": data.get("name"),
                "description": data.get("description", {}).get("en", "")[:500],
                "current_price": md.get("current_price", {}).get(currency, 0),
                "market_cap": md.get("market_cap", {}).get(currency, 0),
                "market_cap_rank": md.get("market_cap_rank"),
                "total_volume": md.get("total_volume", {}).get(currency, 0),
                "high_24h": md.get("high_24h", {}).get(currency, 0),
                "low_24h": md.get("low_24h", {}).get(currency, 0),
                "price_change_percentage_24h": md.get("price_change_percentage_24h", 0),
                "price_change_percentage_7d": md.get("price_change_percentage_7d"),
                "price_change_percentage_30d": md.get("price_change_percentage_30d"),
                "circulating_supply": md.get("circulating_supply", 0),
                "total_supply": md.get("total_supply"),
                "max_supply": md.get("max_supply"),
                "ath": md.get("ath", {}).get(currency, 0),
                "ath_change_percentage": md.get("ath_change_percentage", {}).get(currency, 0),
                "ath_date": md.get("ath_date", {}).get(currency, ""),
                "last_updated": md.get("last_updated", ""),
            }
            cache[key] = result
            stale_cache[key] = result
            return result
        except Exception:
            pass
        # Fallback: CoinPaprika or CoinLore
        try:
            result = await self._fetch_backup_detail(coin_id, currency)
            if result:
                cache[key] = result
                stale_cache[key] = result
                return result
        except Exception:
            return stale_cache.get(key, {"error": "unavailable"})
        return stale_cache.get(key, {"error": "not_found"})

    async def get_global_data(self) -> dict:
        key = "global"
        if key in cache:
            return cache[key]
        try:
            d = (await self._fetch_with_retry(
                f"{settings.COINGECKO_BASE_URL}/global", {}
            )).get("data", {})
            result = {
                "total_market_cap": d.get("total_market_cap", {}),
                "total_volume": d.get("total_volume", {}),
                "market_cap_percentage": d.get("market_cap_percentage", {}),
                "active_cryptocurrencies": d.get("active_cryptocurrencies", 0),
                "markets": d.get("markets", 0),
                "market_cap_change_percentage_24h_usd": d.get("market_cap_change_percentage_24h_usd", 0),
            }
            cache[key] = result
            stale_cache[key] = result
            return result
        except Exception:
            pass
        # Fallback: CoinPaprika, then CoinLore, only in USD
        for fetch in (self._fetch_paprika_global, self._fetch_coinlore_global):
            try:
                result = await fetch()
                cache[key] = result
                stale_cache[key] = result
                return result
            except Exception as e:
                logger.warning(f"{fetch.__name__} failed: {e!r}")
        return stale_cache.get(key, {})

    async def _fetch_paprika_global(self) -> dict:
        resp = await http_client.get("https://api.coinpaprika.com/v1/global")
        resp.raise_for_status()
        d = resp.json()
        return {
            "total_market_cap": {"usd": d["market_cap_usd"]},
            "total_volume": {"usd": d["volume_24h_usd"]},
            "market_cap_percentage": {"btc": d["bitcoin_dominance_percentage"]},
            "active_cryptocurrencies": d["cryptocurrencies_number"],
            "markets": None,
            "market_cap_change_percentage_24h_usd": d["market_cap_change_24h"],
        }

    async def _fetch_coinlore_global(self) -> dict:
        resp = await http_client.get(f"{COINLORE_URL}/global/")
        resp.raise_for_status()
        d = resp.json()["data"]
        return {
            "total_market_cap": {"usd": _number(d["total_mcap"])},
            "total_volume": {"usd": _number(d["total_volume"])},
            "market_cap_percentage": {"btc": _number(d["btc_d"]), "eth": _number(d["eth_d"])},
            "active_cryptocurrencies": d["coins_count"],
            "markets": None,
            "market_cap_change_percentage_24h_usd": _number(d["mcap_change"]),
        }

    async def search_coins(self, query: str) -> list[dict]:
        key = f"search_{query}"
        if key in cache:
            return cache[key]
        try:
            coins = (await self._fetch_with_retry(
                f"{settings.COINGECKO_BASE_URL}/search",
                params={"query": query},
            )).get("coins", [])
            result = [
                {
                    "id": c.get("id"),
                    "name": c.get("name"),
                    "symbol": c.get("symbol"),
                    "market_cap_rank": c.get("market_cap_rank"),
                }
                for c in coins[:10]
            ]
            cache[key] = result
            stale_cache[key] = result
            return result
        except Exception:
            pass
        # Fallback: CoinPaprika or CoinLore
        try:
            resp = await http_client.get(
                "https://api.coinpaprika.com/v1/search/",
                params={"q": query, "c": "currencies", "limit": 10},
            )
            resp.raise_for_status()
            result = [
                {
                    "id": c.get("id"),
                    "name": c.get("name"),
                    "symbol": c.get("symbol"),
                    "market_cap_rank": c.get("rank") or None,
                }
                for c in resp.json().get("currencies", [])
            ]
            cache[key] = result
            stale_cache[key] = result
            return result
        except Exception as e:
            logger.warning(f"CoinPaprika search failed: {e!r}")
        # Last resort: look in the 250 largest coins
        try:
            wanted = query.strip().lower()
            result = [
                {"id": c["id"], "name": c["name"], "symbol": c["symbol"], "market_cap_rank": c["rank"]}
                for c in await self._fetch_backup_tickers("usd")
                if wanted in c["name"].lower() or wanted in c["symbol"].lower()
            ][:10]
            cache[key] = result
            return result
        except Exception:
            return stale_cache.get(key, [])

    async def _fetch_backup_tickers(self, currency: str) -> list[dict]:
        """Top 250 coins in CoinPaprika's format, shared by every endpoint to save its monthly quota."""
        cur = currency.upper()
        key = f"tickers_{cur}"
        if key in cache:
            return cache[key]
        try:
            resp = await http_client.get(
                "https://api.coinpaprika.com/v1/tickers", params={"limit": 250, "quotes": cur}
            )
            resp.raise_for_status()
            tickers = resp.json()
        except Exception as e:
            logger.warning(f"CoinPaprika tickers failed, using CoinLore: {e!r}")
            tickers = await self._fetch_coinlore_tickers(cur)
        cache[key] = tickers
        return tickers

    async def _fetch_coinlore_tickers(self, cur: str) -> list[dict]:
        coins = []
        for start, limit in ((0, 100), (100, 100), (200, 50)):
            resp = await http_client.get(
                f"{COINLORE_URL}/tickers/", params={"start": start, "limit": limit, "currency": cur}
            )
            resp.raise_for_status()
            coins += resp.json()["data"]
        # CoinLore ranks Dogecoin thousands of places too low, so it has to be asked for.
        resp = await http_client.get(f"{COINLORE_URL}/ticker/", params={"id": 2, "currency": cur})
        resp.raise_for_status()
        coins += resp.json()["data"]
        coins = {c["id"]: c for c in coins}.values()
        coins = sorted(coins, key=lambda c: _number(c.get("market_cap_usd")) or 0, reverse=True)
        return [
            {
                "id": f"{c['symbol']}-{c['nameid']}".lower(),
                "symbol": c["symbol"],
                "name": c["name"],
                "rank": rank,
                "total_supply": _number(c.get("total_supply")),
                "max_supply": _number(c.get("max_supply")),
                "quotes": {
                    cur: {
                        "price": _number(c.get("price", c["price_usd"])),
                        "market_cap": _number(c.get("market_cap", c.get("market_cap_usd"))),
                        "volume_24h": _number(c.get("volume_24h", c.get("volume_24h_usd"))),
                        "percent_change_24h": _number(c.get("percent_change_24h")),
                        "percent_change_7d": _number(c.get("percent_change_7d")),
                    }
                },
            }
            for rank, c in enumerate(coins, start=1)
        ]

    async def _fetch_backup_detail(self, coin_id: str, currency: str) -> dict | None:
        c = _find_ticker(await self._fetch_backup_tickers(currency), coin_id)
        if not c:
            return None
        q = c["quotes"][currency.upper()]
        return {
            "id": coin_id,
            "symbol": c.get("symbol"),
            "name": c.get("name"),
            "description": "",
            "current_price": q.get("price", 0),
            "market_cap": q.get("market_cap", 0),
            "market_cap_rank": c.get("rank"),
            "total_volume": q.get("volume_24h", 0),
            "high_24h": None,
            "low_24h": None,
            "price_change_percentage_24h": q.get("percent_change_24h", 0),
            "price_change_percentage_7d": q.get("percent_change_7d"),
            "price_change_percentage_30d": q.get("percent_change_30d"),
            "circulating_supply": round(q["market_cap"] / q["price"]) if q.get("market_cap") and q.get("price") else None,
            "total_supply": c.get("total_supply"),
            "max_supply": c.get("max_supply"),
            "ath": q.get("ath_price"),
            "ath_change_percentage": q.get("percent_from_price_ath"),
            "ath_date": q.get("ath_date") or "",
            "last_updated": c.get("last_updated") or "",
        }

    async def _fetch_backup_coins(self, ids: list[str], currency: str) -> list[dict]:
        """CoinPaprika data for the requested coins, in request order and with the requested IDs."""
        cur = currency.upper()
        tickers = await self._fetch_backup_tickers(currency)
        result = []
        for coin_id in ids:
            c = _find_ticker(tickers, coin_id)
            if not c:
                continue
            quote = c.get("quotes", {}).get(cur, {})
            result.append({
                "id": coin_id,
                "name": c.get("name"),
                "symbol": c.get("symbol"),
                "current_price": quote.get("price", 0),
                "market_cap": quote.get("market_cap", 0),
                "market_cap_rank": c.get("rank"),
                "total_volume": quote.get("volume_24h", 0),
                "price_change_percentage_24h": quote.get("percent_change_24h", 0),
                "price_change_percentage_7d": quote.get("percent_change_7d", 0),
            })
        return result

    async def get_coins_bulk(self, ids: list[str], currency: str = "usd") -> list[dict]:
        key = f"bulk_{','.join(sorted(ids))}_{currency}"
        if key in cache:
            return cache[key]
        try:
            data = await self._fetch_with_retry(
                f"{settings.COINGECKO_BASE_URL}/coins/markets",
                params={
                    "vs_currency": currency,
                    "ids": ",".join(ids),
                    "order": "market_cap_desc",
                    "per_page": len(ids),
                    "page": 1,
                    "sparkline": "false",
                    "price_change_percentage": "7d",
                },
            )
            if data:
                cache[key] = data
                stale_cache[key] = data
                return data
        except Exception:
            pass
        # Fallback: CoinPaprika or CoinLore
        try:
            data = await self._fetch_backup_coins(ids, currency)
            if data:
                cache[key] = data
                stale_cache[key] = data
                return data
        except Exception:
            pass
        return stale_cache.get(key, [])

    async def compare_coins(self, coin1: str, coin2: str, currency: str = "usd") -> dict:
        key = f"compare_{coin1}_{coin2}_{currency}"
        if key in cache:
            return cache[key]
        try:
            data = await self._fetch_with_retry(
                f"{settings.COINGECKO_BASE_URL}/coins/markets",
                params={
                    "vs_currency": currency,
                    "ids": f"{coin1},{coin2}",
                    "sparkline": "false",
                    "price_change_percentage": "7d",
                },
            )
        except Exception:
            data = []
        # Fallback: CoinPaprika or CoinLore
        if len(data) < 2:
            try:
                data = await self._fetch_backup_coins([coin1, coin2], currency)
            except Exception:
                return {"error": "Failed to compare coins. Try again later."}
            if len(data) < 2:
                return {"error": "One or both coins not found. Use IDs like 'bitcoin', 'ethereum'"}
        # CoinGecko sorts by market cap, not by the order requested.
        c1, c2 = sorted(data[:2], key=lambda c: c.get("id", "").lower() != coin1.lower())
        result = {
            "coin1": {
                "id": c1.get("id"),
                "name": c1.get("name"),
                "symbol": c1.get("symbol"),
                "current_price": c1.get("current_price", 0),
                "market_cap": c1.get("market_cap", 0),
                "market_cap_rank": c1.get("market_cap_rank"),
                "total_volume": c1.get("total_volume", 0),
                "price_change_24h": c1.get("price_change_percentage_24h", 0),
                "price_change_7d": c1.get("price_change_percentage_7d", 0),
            },
            "coin2": {
                "id": c2.get("id"),
                "name": c2.get("name"),
                "symbol": c2.get("symbol"),
                "current_price": c2.get("current_price", 0),
                "market_cap": c2.get("market_cap", 0),
                "market_cap_rank": c2.get("market_cap_rank"),
                "total_volume": c2.get("total_volume", 0),
                "price_change_24h": c2.get("price_change_percentage_24h", 0),
                "price_change_7d": c2.get("price_change_percentage_7d", 0),
            },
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

    async def get_trending(self) -> dict:
        key = "trending"
        if key in cache:
            return cache[key]
        try:
            data = await self._fetch_with_retry(
                f"{settings.COINGECKO_BASE_URL}/search/trending", {}, has_backup=False
            )
            coins = data.get("coins", [])
            result = {
                "trending": [
                    {
                        "id": c.get("item", {}).get("id"),
                        "name": c.get("item", {}).get("name"),
                        "symbol": c.get("item", {}).get("symbol"),
                        "market_cap_rank": c.get("item", {}).get("market_cap_rank"),
                        "price_btc": c.get("item", {}).get("price_btc"),
                        "score": c.get("item", {}).get("score"),
                    }
                    for c in coins
                ]
            }
            cache[key] = result
            stale_cache[key] = result
            return result
        except Exception:
            return stale_cache.get(key, {"trending": []})

    async def get_price_history(
        self, coin_id: str, days: int = 30, currency: str = "usd"
    ) -> dict:
        key = f"history_{coin_id}_{days}_{currency}"
        if key in cache:
            return cache[key]

        # Try CoinGecko first
        cg_days = days if days <= 365 else "max"
        try:
            data = await self._fetch_with_retry(
                f"{settings.COINGECKO_BASE_URL}/coins/{coin_id}/market_chart",
                params={"vs_currency": currency, "days": cg_days, "interval": "daily"},
            )
            prices = data.get("prices", [])
            market_caps = data.get("market_caps", [])
            volumes = data.get("total_volumes", [])

            if prices:
                result = {
                    "coin_id": coin_id,
                    "currency": currency,
                    "days": days,
                    "source": "coingecko",
                    "prices": [
                        {"timestamp": int(p[0] / 1000), "price": p[1]}
                        for p in prices
                    ],
                    "market_caps": [
                        {"timestamp": int(p[0] / 1000), "market_cap": p[1]}
                        for p in market_caps
                    ],
                    "volumes": [
                        {"timestamp": int(p[0] / 1000), "volume": p[1]}
                        for p in volumes
                    ],
                    "summary": {},
                }
                price_vals = [p[1] for p in prices]
                if price_vals:
                    result["summary"] = {
                        "start_price": round(price_vals[0], 2),
                        "end_price": round(price_vals[-1], 2),
                        "high": round(max(price_vals), 2),
                        "low": round(min(price_vals), 2),
                        "change_pct": round(
                            ((price_vals[-1] - price_vals[0]) / price_vals[0]) * 100, 2
                        ) if price_vals[0] else 0,
                    }
                cache[key] = result
                stale_cache[key] = result
                return result
        except Exception:
            pass

        # Fallback: Yahoo Finance (no rate limit)
        yahoo_symbol = self._coin_id_to_yahoo(coin_id)
        try:
            period2 = int(time.time())
            period1 = period2 - (days * 86400)
            resp = await http_client.get(
                f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}",
                params={"period1": period1, "period2": period2, "interval": "1d"},
                headers={"User-Agent": "Mozilla/5.0"},
            )
            resp.raise_for_status()
            data = resp.json()
            result_obj = data["chart"]["result"][0]
            timestamps = result_obj["timestamp"]
            quote = result_obj["indicators"]["quote"][0]
            closes = quote["close"]
            volumes_raw = quote["volume"]

            prices = []
            volumes = []
            for i, ts in enumerate(timestamps):
                if closes[i] is not None:
                    prices.append({"timestamp": ts, "price": round(closes[i], 2)})
                if volumes_raw[i] is not None:
                    volumes.append({"timestamp": ts, "volume": volumes_raw[i]})

            price_vals = [p["price"] for p in prices]
            result = {
                "coin_id": coin_id,
                "currency": currency,
                "days": days,
                "source": "yahoo_finance",
                "prices": prices,
                "market_caps": [],
                "volumes": volumes,
                "summary": {},
            }
            if price_vals:
                result["summary"] = {
                    "start_price": round(price_vals[0], 2),
                    "end_price": round(price_vals[-1], 2),
                    "high": round(max(price_vals), 2),
                    "low": round(min(price_vals), 2),
                    "change_pct": round(
                        ((price_vals[-1] - price_vals[0]) / price_vals[0]) * 100, 2
                    ) if price_vals[0] else 0,
                }
            cache[key] = result
            stale_cache[key] = result
            return result
        except Exception:
            pass

        return stale_cache.get(key, {"error": "Failed to fetch price history. Try coin_id like 'bitcoin' or 'ethereum'."})

    async def get_correlation(
        self, coin_ids: list[str], days: int = 30, vs_currency: str = "usd"
    ) -> dict:
        key = f"corr_{','.join(sorted(coin_ids))}_{days}"
        if key in cache:
            return cache[key]

        all_series: dict[str, list[float]] = {}

        for cid in coin_ids:
            if cid.lower() in ("s&p500", "sp500", "spy", "^gspc"):
                prices = await self._fetch_sp500_prices(days)
            else:
                # Try CoinGecko first
                prices = []
                try:
                    data = await self._fetch_with_retry(
                        f"{settings.COINGECKO_BASE_URL}/coins/{cid}/market_chart",
                        params={"vs_currency": vs_currency, "days": days, "interval": "daily"},
                    )
                    raw = data.get("prices", [])
                    prices = [p[1] for p in raw]
                except Exception:
                    pass

                # Fallback: Yahoo Finance
                if len(prices) < 3:
                    yahoo_sym = self._coin_id_to_yahoo(cid)
                    try:
                        period2 = int(time.time())
                        period1 = period2 - (days * 86400)
                        resp = await http_client.get(
                            f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_sym}",
                            params={"period1": period1, "period2": period2, "interval": "1d"},
                            headers={"User-Agent": "Mozilla/5.0"},
                        )
                        resp.raise_for_status()
                        yahoo_data = resp.json()
                        closes = yahoo_data["chart"]["result"][0]["indicators"]["quote"][0]["close"]
                        prices = [c for c in closes if c is not None]
                    except Exception:
                        pass
                        pass

            all_series[cid] = prices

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
    def _coin_id_to_yahoo(coin_id: str) -> str:
        mapping = {
            "bitcoin": "BTC-USD",
            "ethereum": "ETH-USD",
            "binancecoin": "BNB-USD",
            "ripple": "XRP-USD",
            "cardano": "ADA-USD",
            "solana": "SOL-USD",
            "polkadot": "DOT-USD",
            "dogecoin": "DOGE-USD",
            "avalanche-2": "AVAX-USD",
            "chainlink": "LINK-USD",
            "uniswap": "UNI-USD",
            "litecoin": "LTC-USD",
            "stellar": "XLM-USD",
            "monero": "XMR-USD",
            "tron": "TRX-USD",
            "polygon-pos": "MATIC-USD",
            "matic-network": "MATIC-USD",
            "cosmos": "ATOM-USD",
            "near": "NEAR-USD",
            "aptos": "APT-USD",
            "sui": "SUI-USD",
            "arbitrum": "ARB-USD",
            "optimism": "OP-USD",
            "filecoin": "FIL-USD",
            "aave": "AAVE-USD",
            "maker": "MKR-USD",
            "the-graph": "GRT-USD",
            "algorand": "ALGO-USD",
            "vechain": "VET-USD",
            "internet-computer": "ICP-USD",
            "hedera-hashgraph": "HBAR-USD",
            "render-token": "RNDR-USD",
            "injective-protocol": "INJ-USD",
            "sei-network": "SEI-USD",
            "pepe": "PEPE-USD",
            "bonk": "BONK-USD",
            "floki": "FLOKI-USD",
        }
        cid = coin_id.lower().replace("_", "-")
        if cid in mapping:
            return mapping[cid]
        return f"{cid.upper()}-USD"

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
