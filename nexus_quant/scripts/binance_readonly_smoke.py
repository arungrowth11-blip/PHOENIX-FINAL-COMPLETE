from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import sys
from urllib.parse import urlencode

import aiohttp


SPOT = "https://api.binance.com"
FUTURES = "https://fapi.binance.com"
TIMEOUT = aiohttp.ClientTimeout(total=12, connect=5, sock_read=8)


class ReadOnlySmokeError(RuntimeError):
    pass


def _signed_url(base: str, path: str, params: dict[str, object], secret: str) -> str:
    query = urlencode(params)
    signature = hmac.new(secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{base}{path}?{query}&signature={signature}"


async def _get_json(
    session: aiohttp.ClientSession,
    base: str,
    path: str,
    *,
    params: dict[str, object] | None = None,
    api_key: str | None = None,
    api_secret: str | None = None,
) -> object:
    headers = {"Accept": "application/json"}
    url = f"{base}{path}"
    if api_key:
        headers["X-MBX-APIKEY"] = api_key
    if api_secret:
        if not api_key:
            raise ReadOnlySmokeError("Signed request has no API key")
        url = _signed_url(base, path, params or {}, api_secret)
        params = None
    try:
        async with session.get(url, params=params, headers=headers) as response:
            if response.status in {403, 451}:
                raise ReadOnlySmokeError(
                    f"{base} returned HTTP {response.status}; region or endpoint eligibility is blocking access"
                )
            if response.status != 200:
                # Do not print response bodies, query strings, signatures or account payloads.
                raise ReadOnlySmokeError(f"{base}{path} returned HTTP {response.status}")
            try:
                return await response.json(content_type=None)
            except (aiohttp.ContentTypeError, json.JSONDecodeError) as exc:
                raise ReadOnlySmokeError(f"{base}{path} returned a non-JSON response") from exc
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise ReadOnlySmokeError(f"{base}{path} network request failed: {type(exc).__name__}") from exc


async def run_smoke() -> dict[str, object]:
    api_key = os.getenv("BINANCE_API_KEY", "").strip()
    api_secret = os.getenv("BINANCE_API_SECRET", "").strip()
    if not api_key or not api_secret:
        raise ReadOnlySmokeError("BINANCE_API_KEY and BINANCE_API_SECRET are required in the VPS runtime")

    checks: list[str] = []
    async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
        # Obtain exchange clocks first; signed timestamps are never taken from the VPS clock.
        spot_clock = await _get_json(session, SPOT, "/api/v3/time")
        futures_clock = await _get_json(session, FUTURES, "/fapi/v1/time")
        spot_ms = int(spot_clock["serverTime"])
        futures_ms = int(futures_clock["serverTime"])
        checks.extend(["spot_server_time", "futures_server_time"])

        # Spot public market-data and instrument contract.
        spot_ping = await _get_json(session, SPOT, "/api/v3/ping")
        if spot_ping != {}:
            raise ReadOnlySmokeError("Binance Spot ping response is malformed")
        spot_info = await _get_json(
            session, SPOT, "/api/v3/exchangeInfo", params={"symbol": "BTCUSDT"}
        )
        spot_rows = spot_info.get("symbols", []) if isinstance(spot_info, dict) else []
        spot_btc = next((row for row in spot_rows if row.get("symbol") == "BTCUSDT"), None)
        if not spot_btc or spot_btc.get("status") != "TRADING":
            raise ReadOnlySmokeError("Binance Spot BTCUSDT instrument is not reported as TRADING")
        spot_price = await _get_json(
            session, SPOT, "/api/v3/ticker/price", params={"symbol": "BTCUSDT"}
        )
        if not isinstance(spot_price, dict) or float(spot_price.get("price", 0)) <= 0:
            raise ReadOnlySmokeError("Binance Spot BTCUSDT price is invalid")
        checks.extend(["spot_ping", "spot_exchange_info", "spot_ticker"])

        # Signed Spot account read confirms API-key authentication; account details are not logged.
        spot_account_clock = await _get_json(session, SPOT, "/api/v3/time")
        spot_account_ms = int(spot_account_clock["serverTime"])
        spot_account = await _get_json(
            session, SPOT, "/api/v3/account",
            params={"timestamp": spot_account_ms, "recvWindow": 5000},
            api_key=api_key, api_secret=api_secret,
        )
        if not isinstance(spot_account, dict) or "balances" not in spot_account:
            raise ReadOnlySmokeError("Binance Spot signed account response is incomplete")
        checks.append("spot_signed_readonly_account")

        # Futures public market data, index/mark/funding and the live perpetual contract metadata.
        futures_ping = await _get_json(session, FUTURES, "/fapi/v1/ping")
        if futures_ping != {}:
            raise ReadOnlySmokeError("Binance Futures ping response is malformed")
        premium = await _get_json(
            session, FUTURES, "/fapi/v1/premiumIndex", params={"symbol": "BTCUSDT"}
        )
        required = ("markPrice", "indexPrice", "lastFundingRate", "nextFundingTime")
        if not isinstance(premium, dict) or any(premium.get(field) in (None, "") for field in required):
            raise ReadOnlySmokeError("Binance Futures mark/index/funding snapshot is incomplete")
        if float(premium["markPrice"]) <= 0 or float(premium["indexPrice"]) <= 0:
            raise ReadOnlySmokeError("Binance Futures mark/index price is invalid")
        futures_info = await _get_json(
            session, FUTURES, "/fapi/v1/exchangeInfo", params={"symbol": "BTCUSDT"}
        )
        futures_rows = futures_info.get("symbols", []) if isinstance(futures_info, dict) else []
        futures_btc = next((row for row in futures_rows if row.get("symbol") == "BTCUSDT"), None)
        if not futures_btc or futures_btc.get("contractType") != "PERPETUAL" or futures_btc.get("status") != "TRADING":
            raise ReadOnlySmokeError("Binance USDⓈ-M BTCUSDT perpetual metadata is not tradable")
        filters = {item.get("filterType"): item for item in futures_btc.get("filters", [])}
        for required_filter in ("PRICE_FILTER", "LOT_SIZE"):
            if required_filter not in filters:
                raise ReadOnlySmokeError(f"Binance Futures metadata is missing {required_filter}")
        checks.extend(["futures_ping", "futures_mark_index_funding", "futures_exchange_info_filters"])

        # Signed Futures account and maintenance leverage tiers are GET-only endpoints.
        futures_account_clock = await _get_json(session, FUTURES, "/fapi/v1/time")
        futures_account_ms = int(futures_account_clock["serverTime"])
        futures_account = await _get_json(
            session, FUTURES, "/fapi/v2/account",
            params={"timestamp": futures_account_ms, "recvWindow": 5000},
            api_key=api_key, api_secret=api_secret,
        )
        if not isinstance(futures_account, dict) or "assets" not in futures_account:
            raise ReadOnlySmokeError("Binance Futures signed account response is incomplete")
        checks.append("futures_signed_readonly_account")

        bracket_clock = await _get_json(session, FUTURES, "/fapi/v1/time")
        bracket_ms = int(bracket_clock["serverTime"])
        brackets = await _get_json(
            session, FUTURES, "/fapi/v1/leverageBracket",
            params={"symbol": "BTCUSDT", "timestamp": bracket_ms, "recvWindow": 5000},
            api_key=api_key, api_secret=api_secret,
        )
        bracket_rows = brackets if isinstance(brackets, list) else [brackets]
        if not any(
            row.get("symbol") == "BTCUSDT" and row.get("brackets")
            for row in bracket_rows if isinstance(row, dict)
        ):
            raise ReadOnlySmokeError("Binance Futures signed leverage-bracket response is incomplete")
        checks.append("futures_signed_maintenance_tiers")

    return {
        "status": "PASS",
        "venue": "BINANCE",
        "symbol": "BTCUSDT",
        "checks": checks,
        "read_only_api_authentication": "PASS",
        "live_order_calls": 0,
        "withdrawal_calls": 0,
        "account_payloads_logged": False,
        "note": "Endpoint smoke verifies network/API-key access only; it does not prove that Binance has disabled permissions outside this application.",
    }


def main() -> int:
    try:
        result = asyncio.run(run_smoke())
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception as exc:
        # Avoid printing raw HTTP bodies, URLs, signatures, keys or account details.
        print(
            json.dumps({
                "status": "FAIL",
                "error_type": type(exc).__name__,
                "message": str(exc)[:240],
                "live_order_calls": 0,
            }),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
