# NEXUS QUANT 0.2.2

A standalone multi-exchange crypto perpetuals research terminal with a persistent paper portfolio.

## Safety boundary

- Public market-data endpoints only; exchange API keys are not requested or stored.
- Binance USD-M, Bybit V5 linear and OKX V5 USDT swap adapters implement one canonical market-data contract.
- One scan uses one exchange only; candles are never blended across venues.
- Only closed, time-aligned, OHLC-valid candles pass validation. Duplicate timestamps, malformed OHLC, stale/open candles and material data gaps fail closed.
- Outputs are `CANDIDATE_ONLY` or `WAIT`. Scores are rule scores, not probabilities or evidence of a trading edge.
- Paper ledger is simulated at a maximum 1x leverage by default. It includes configured fees and adverse slippage, per-idea risk, per-position notional, portfolio stop-risk, open-position count, daily-loss and persistent peak-drawdown controls.
- Paper opens require a recent scan, fresh exchange bid/ask and a bounded price drift from the candidate.
- **No live order, cancel, leverage, transfer, withdrawal or exchange account route exists.**
- Dashboard binds to loopback and refuses non-loopback binding while authentication, authorization, TLS and tenant isolation are absent.

## Architecture

`app/exchange/` contains venue-specific read-only adapters. `app/market_data/` defines canonical Market/Candle objects and validation. `app/engine/` contains deterministic indicators and a multi-timeframe rule filter. `app/services/scanner.py` orchestrates failover and stores scan reports. `app/paper/` implements the simulated SQLite ledger. FastAPI and the static dashboard live in `app/main.py` and `app/web/`.

## Run locally

Python 3.11+:

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m app.main
```

Open `http://127.0.0.1:8080`. Start with `EXCHANGE_PRIORITY=BYBIT,OKX,BINANCE`. Safe defaults are in `.env.example`.

## Continuous quality checks

Repository-root workflows:
- `.github/workflows/nexus-quant-ci.yml`: Python 3.11/3.12/3.13 tests, compile and wheel/sdist packaging.
- `.github/workflows/nexus-quant-live-paper-e2e.yml`: independent live public-data validation for all venues and real-data scans with isolated local paper accounts.
- `.github/dependabot.yml`: weekly Python dependency and Actions update checks.

These checks must complete on the target branch before the associated gates are reported as passed.

## Diagnostics

```bash
python scripts/live_exchange_check.py
python scripts/paper_e2e_check.py
```

Both commands use the application adapters and real public exchange endpoints. The paper E2E check creates only temporary local SQLite accounts. Network restrictions or exchange errors remain failures; neither command substitutes synthetic market data.

## Paper portfolio workflow

1. Run a scan and wait for a `CANDIDATE_ONLY` row.
2. Choose Open paper. The backend obtains fresh bid/ask on the same exchange as the signal.
3. Quantity is capped by risk budget and position notional; portfolio gates are checked before SQLite commit.
4. Refresh marks uses current bid/ask and simulates stop/target exits if crossed.
5. Close simulates a manual exit. There is no exchange execution bridge.

## Known limitations

Funding cashflows, maintenance margin, liquidation, exchange quantity/price filters, maker/taker fee tiers, partial fills, order-book impact, authentication/RBAC and remote multi-user operation are not implemented. This is a paper research application, not a production live trading system. Profitability has not been established.
## External gate semantics

The GitHub public-data/paper E2E workflow preserves diagnostic exit codes (`pipefail`). A venue returning a geo-restriction, access-denied response, timeout, invalid instrument or unusable candle series is a failed gate—not a skip and not replaced with test data. The strict release gate requires every configured venue to validate and complete its own real-data scan. A local paper account is initialized per venue; the scan never creates a paper or live order.
