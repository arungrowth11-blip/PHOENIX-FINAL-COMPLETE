# Data Specification (Batch 1)

## Overview
Data integrity is paramount. Never manufacture missing exchange data. Preserve timestamps and timezone semantics. Use closed/confirmed candles only. Minimum warm-up candles required.

## Candle Data Requirements

| Field | Type | Validation |
|-------|------|------------|
| `open` | float | > 0, must be <= high |
| `high` | float | >= max(open, close), > 0 |
| `low` | float | <= min(open, close), > 0 |
| `close` | float | > 0, must be <= high |
| `volume` | float | >= 0 |
| `quote_volume` | float | optional |

## Timestamp Semantics
- All timestamps must be UTC ISO-8601: `YYYY-MM-DDTHH:MM:SSZ`
- Stale data: candles older than `OK_TIMEOUT_SECONDS` (default 300s) must trigger STALE outcome.
- Clock drift checked via `timeutils.drift_check()` (max 5s default).

## Validation Rules (enforced in `database.py:validate_candle()`)
- `high >= max(open, close)`
- `low <= min(open, close)`
- `high >= low`
- `volume >= 0`
- Price positivity: all OHLC > 0
- No impossible OHLC relationships

## Duplicate Prevention
- `UNIQUE(symbol, timeframe, open_time)` on `candles` table
- `UNIQUE(symbol, timeframe, candle_id)` on `signals` table

## Status Fields
- Candle status: `confirmed` only (stale/unconfirmed candles excluded at data ingestion)
- Signal status: `pending` -> `executed` or `rejected`

## Fail-Closed Behavior
- Missing data -> UNKNOWN outcome, not silently converted to zero.
- Abnormal spreads or invalid volume -> STALE, proceed to WAIT.