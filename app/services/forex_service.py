import re
import time
from datetime import date, timedelta

import httpx
from cachetools import TTLCache

from app.config import settings

cache = TTLCache(maxsize=200, ttl=3600)
http_client = httpx.AsyncClient(timeout=15)

SOURCE = "European Central Bank (via Frankfurter)"

MAJOR_FOREX = [
    "EUR/USD", "GBP/USD", "USD/JPY", "USD/CHF",
    "AUD/USD", "USD/CAD", "NZD/USD",
    "EUR/GBP", "EUR/JPY", "GBP/JPY",
    "USD/CNY", "USD/HKD", "USD/SGD",
]

RANGE_DAYS = {"1mo": 31, "3mo": 92, "6mo": 183, "1y": 365, "5y": 1826}
# The ECB publishes one rate per working day, so short ranges count rates instead of days.
RANGE_RATES = {"1d": 2, "5d": 5}
INTERVALS = {
    "1d": lambda day: day,
    "1wk": lambda day: date.fromisoformat(day).isocalendar()[:2],
    "1mo": lambda day: day[:7],
}


class ForexError(ValueError):
    pass


def _change(current: float, previous: float) -> float:
    return round((current - previous) / previous * 100, 2)


class ForexService:

    async def get_latest_rates(self, base: str = "EUR", symbols: str = "") -> dict:
        key = f"rates_{base}_{symbols}"
        if key in cache:
            return cache[key]

        params = {"from": base}
        if symbols:
            params["to"] = symbols

        try:
            resp = await http_client.get(f"{settings.ECB_RATES_BASE_URL}/latest", params=params)
            resp.raise_for_status()
            data = resp.json()
            result = {
                "base": data.get("base"),
                "date": data.get("date"),
                "rates": data.get("rates", {}),
                "source": "Frankfurter (ECB)",
            }
            cache[key] = result
            return result
        except Exception as e:
            return {"error": str(e)}

    async def _daily_rates(self, start: date, base: str, symbols: str) -> dict[str, dict[str, float]]:
        """Rates of each working day since start, oldest first."""
        resp = await http_client.get(
            f"{settings.ECB_RATES_BASE_URL}/{start}..", params={"base": base, "symbols": symbols}
        )
        if resp.status_code in (404, 422):
            raise ForexError(f"Pair '{base}/{symbols}' is not among the currencies published by the ECB")
        resp.raise_for_status()
        return dict(sorted(resp.json()["rates"].items()))

    async def get_pairs_overview(self) -> dict:
        key = "pairs_overview"
        if key in cache:
            return cache[key]

        currencies = sorted({c for pair in MAJOR_FOREX for c in pair.split("/")} - {"EUR"})
        # Ten days always include two working days, even around Christmas and Easter.
        daily = await self._daily_rates(date.today() - timedelta(days=10), "EUR", ",".join(currencies))
        (_, previous), (day, latest) = list(daily.items())[-2:]

        def rate(rates: dict[str, float], pair: str) -> float:
            base, quote = pair.split("/")
            return rates[quote] / (1 if base == "EUR" else rates[base])

        pairs = [
            {
                "pair": pair,
                "rate": round(rate(latest, pair), 6),
                "change_24h": _change(rate(latest, pair), rate(previous, pair)),
                "previous_close": round(rate(previous, pair), 6),
                "type": "forex",
                "source": "ECB",
            }
            for pair in MAJOR_FOREX
        ]
        result = {"pairs": pairs, "total": len(pairs), "date": day, "timestamp": int(time.time())}
        cache[key] = result
        return result

    async def get_pair_history(self, symbol: str, range_: str = "1mo", interval: str = "1d") -> dict:
        match = re.fullmatch(r"([A-Z]{3})/?([A-Z]{3})", symbol.upper().strip())
        if not match or match[1] == match[2]:
            raise ForexError(
                f"Symbol '{symbol}' is not a currency pair such as EUR/USD. "
                "Stocks and commodities are no longer available"
            )
        if range_ not in RANGE_DAYS and range_ not in RANGE_RATES:
            raise ForexError(f"range must be one of {[*RANGE_RATES, *RANGE_DAYS]}")
        if interval not in INTERVALS:
            raise ForexError(f"interval must be one of {list(INTERVALS)}")

        pair = f"{match[1]}/{match[2]}"
        key = f"hist_{pair}_{range_}_{interval}"
        if key in cache:
            return cache[key]

        today = date.today()
        year_ago = (today - timedelta(days=365)).isoformat()
        start = today - timedelta(days=max(RANGE_DAYS.get(range_, 0), 365))
        daily = await self._daily_rates(start, match[1], match[2])
        closes = [(day, rates[match[2]]) for day, rates in daily.items()]
        if len(closes) < 2:
            raise ForexError(f"The ECB has no recent rates for {pair}")

        if range_ in RANGE_RATES:
            selected = closes[-RANGE_RATES[range_]:]
        else:
            first = (today - timedelta(days=RANGE_DAYS[range_])).isoformat()
            selected = [c for c in closes if c[0] >= first]
        # The last rate of each day, week or month.
        periods = {INTERVALS[interval](day): (day, close) for day, close in selected}

        values = [close for _, close in selected]
        year = [close for day, close in closes if day >= year_ago]
        result = {
            "symbol": pair,
            "type": "forex",
            "range": range_,
            "interval": interval,
            "candles": [
                {"date": day, "timestamp": _midnight(day), "close": close} for day, close in periods.values()
            ],
            "candles_count": len(periods),
            "summary": {
                "current": closes[-1][1],
                "previous_close": closes[-2][1],
                "high": max(values),
                "low": min(values),
                "change_pct": _change(values[-1], values[0]),
                "52w_high": max(year),
                "52w_low": min(year),
            },
            "source": SOURCE,
        }
        cache[key] = result
        return result

    async def get_market_overview(self) -> dict:
        overview = await self.get_pairs_overview()
        return {
            "forex": [
                {"symbol": p["pair"], "price": p["rate"], "change_24h": p["change_24h"], "name": p["pair"]}
                for p in overview["pairs"]
            ],
            "date": overview["date"],
            "timestamp": overview["timestamp"],
            "source": SOURCE,
        }

    async def search_pairs(self, query: str) -> list[dict]:
        query = query.upper().replace("/", "").strip()
        return [{"symbol": p, "type": "forex"} for p in MAJOR_FOREX if query in p.replace("/", "")][:10]


def _midnight(day: str) -> int:
    """Unix time of the start of a day, in UTC."""
    return (date.fromisoformat(day) - date(1970, 1, 1)).days * 86400


forex_service = ForexService()
