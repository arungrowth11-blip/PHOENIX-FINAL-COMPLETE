# PHOENIX Data Specification

## Market-data rules

- Use public market-data endpoints only.
- Use USDT-margined perpetual instruments only.
- Preserve exchange timestamps and normalize timezone semantics.
- Reject NaN, infinity, impossible OHLC relationships, negative volume, duplicate or out-of-order candles.
- Only confirmed/closed candles may enter strategy feature calculations.
- Missing evidence remains UNKNOWN / DATA_UNAVAILABLE; it is never converted to a positive signal.

## Multi-timeframe contract

The decision stack is ordered as 4h macro -> 1h trend -> 15m signal -> 5m entry. Each evidence item carries a UTC timestamp, directional bias, strength and explicit confirmation flag. Out-of-order or unconfirmed evidence is rejected.

## Lookahead prevention

Backtest strategies receive only history through the current confirmed candle. Any resulting order intent is executed at the next candle open. Same-candle close fills are not permitted by the backtest harness.
