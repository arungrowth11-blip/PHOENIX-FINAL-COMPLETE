# NEXUS QUANT 0.2.2 — Verification Record

Verification date: 2026-12-26 (UTC)

## Summary

| Area | Result | What this proves |
|---|---|---|
| Unit and contract tests | PASS — 44 tests | Canonical validation, adapter parsing, strategy calculations, scanner recovery, paper risk controls, non-finite input rejection and API security gates pass in the local Python runtime. |
| Scanner repeat/recovery | PASS | Independent scans persist separately; transient provider failures recover; all-provider outage returns DATA_UNAVAILABLE with no decisions. |
| Dashboard/API end-to-end | PASS | Dashboard, health/state endpoints, scan, paper open/mark/close, drift rejection, HTTP security headers, database-aware health checks and remote-bind guard passed. |
| Binance native live adapter check | BLOCKED | The app's build-container runtime could not resolve/reach the Binance Futures host. |
| Bybit native live adapter check | BLOCKED | The app's build-container runtime timed out/resolution-failed against Bybit. |
| OKX native live adapter check | BLOCKED | The app's build-container runtime could not resolve/reach OKX. |
| Independent public OKX market-data retrieval | PASS, external gateway | Public OKX endpoint responses and candle values were retrieved independently; this is not proof of the application's native HTTP adapter. |
| Real-candle strategy replay | PASS, external replay | Confirmed public candles were independently replayed through documented EMA/RSI/ATR calculations; no orders were placed. |

## Real public candle replay

Source: OKX V5 public market candles for BTC-USDT-SWAP retrieved 2026-12-26 at approximately 02:31 UTC. The API returned 60 rows per timeframe; 55 confirmed bars were used. Exchange timestamps were checked against expected completed intervals. A separate live instrument/ticker lookup at approximately 02:37 UTC identified a live linear USDT-settled swap.

| Timeframe | Confirmed bars used | EMA 20 | EMA 50 | Trend |
|---|---:|---:|---:|---|
| 4H | 55 | 48,396.23 | 46,967.36 | Bullish |
| 1H | 55 | 49,652.73 | 48,952.10 | Bullish |
| 30m | 55 | 49,777.85 | 49,695.39 | Bullish |

30m Wilder RSI(14): 61.64. 30m Wilder ATR(14): 267.17, approximately 0.534% of last close. The documented rule filter returned CANDIDATE_ONLY / LONG for that captured market state. This is a rule-filter result, not a probability, recommendation or profitability claim.

**Evidence boundary:** the candle response was fetched through an independent web-fetch environment because the build container could not resolve/reach exchange endpoints. Calculations used the documented EMA/Wilder RSI/Wilder ATR formulas. The application's own live adapter did not complete the three-venue connectivity check in the build container.

## Local test suite

Executed in the build container:

```text
python -m pytest -q
44 passed
```

Adapter contract tests use deterministic test-only exchange response fixtures; they test response parsing and normalization, not external connectivity. Paper API integration uses injected deterministic exchange behavior to verify that local paper operations never invoke real order routes. Those tests are separate from live public endpoint checks.

## Hardening and non-claims

- UTC-day loss threshold uses the persisted UTC-day starting-equity snapshot.
- Paper open/close/mark reject non-finite values and crossed/invalid quotes.
- Health endpoint checks SQLite health and returns unhealthy status on failure.
- HTTP security headers are present.
- App refuses non-loopback binds while remote auth/RBAC/TLS/tenant isolation are absent.
- No live orders, API keys or trading credentials were used.
- Test-created paper positions exist only in temporary databases.
- CANDIDATE_ONLY is a research state, not an execution instruction.
- No profitability, win rate, edge or production live-trading readiness is claimed.

## Exchange API references

- Binance USD-M Futures public REST: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api
- Bybit V5 market/instruments and public market data: https://bybit-exchange.github.io/docs/v5/market/instrument
- OKX V5 public market candles: https://www.okx.com/docs-v5/en/#rest-api-market-data-get-candlesticks
