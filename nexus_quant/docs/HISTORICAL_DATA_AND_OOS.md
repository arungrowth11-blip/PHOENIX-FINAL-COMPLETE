# Historical data and OOS acceptance

The live data collector is `scripts/collect_historical_dataset.py`. It fetches 90–180 days of confirmed 4h/1h/30m traded candles, matching 30m historical mark-price candles, the exchange instrument specification, maintenance tiers and actual settled funding history with historical funding-time marks.

The dataset is archived with a SHA-256 manifest. Loading verifies every hash, path and file size, minimum bar count, exact contiguous intervals, same-instrument metadata, complete funding mark prices and matching 30m traded/mark timestamps.

Run:
```bash
python scripts/collect_historical_dataset.py --exchange OKX --symbol BTCUSDT --days 90 --output ./data/historical
python scripts/run_oos_walk_forward.py ./data/historical/ARCHIVE.nqh.zip --training-days 30 --test-days 30 --output ./reports
```

## Walk-forward design

- The rule set is fixed (4h/1h/30m EMA20/EMA50 alignment, RSI14 bands, ATR14 volatility ceiling). No threshold search or optimisation is performed on the OOS period.
- Signals are evaluated only after all component candles have closed. Execution is modelled at the next 30m open, with exchange contract multiplier/lot/tick filters, fee, adverse slippage, funding and isolated maintenance tiers.
- Mark-price OHLC drives liquidation checks. Liquidation is tested before stop/target. If stop and target both touch the same candle, the stop is assumed first.
- Funding is charged at its actual timestamp using the exact 1m historical mark price. Missing mark data rejects the dataset.
- Each fold uses prior bars only for indicator context; all reported trades are confined to the forward test window. Positions are closed at fold end.
- OOS metrics include net PnL, win rate, profit factor, expectancy, max drawdown, funding and fees.

## Important caveats

The current exchange maintenance-tier snapshot is stored with the dataset but is not a historical, timestamped tier reconstruction. Results therefore label the tier basis as a current snapshot at collection time. The engine does not claim an exact historical exchange liquidation replay. The model does not include order-book depth impact, partial fills, insurance-fund/ADL, cross-margin or account-level portfolio offsets. No return metric is a forecast or profitability guarantee.

A successful script run proves the dataset and calculation completed; it does not prove a positive edge. An insufficient dataset, missing mark, missing funding event, data gap, stale data or malformed checksum must fail the run.
