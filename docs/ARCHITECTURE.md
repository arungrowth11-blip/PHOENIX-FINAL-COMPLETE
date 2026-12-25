# PHOENIX FINAL Architecture (Batch 1)

## High-Level Overview
Predictive Hybrid Engine for Omni-market Networked Intelligence eXecution.
Production-grade crypto perpetual-futures research, signal, paper-trading,
monitoring and self-healing platform.

## Priority Order (absolute)
1. SURVIVAL
2. CAPITAL PRESERVATION
3. RISK CONTROL
4. DATA INTEGRITY
5. SYSTEM RELIABILITY
6. EXECUTION QUALITY
7. EDGE SURVIVAL
8. PROFITABILITY

## "No trade", WAIT, CASH and UNKNOWN are valid decisions.

## Architecture Domains
- `core/` — Outcomes (OK/STALE/UNKNOWN), time utilities, structured logging, validated config, SQLite foundation
- `config/` — Environment-driven settings with hard clamps
- `agents/` — (Batch 2)
- `data/` — Candle data management, validation, timestamp handling
- `exchange/` — Exchange abstraction (Batch 2, paper-only)
- `features/` — Feature extraction (Batch 2)
- `regime/` — 3-state Gaussian HMM regime estimation -> 6 mapped regimes (Batch 2)
- `strategies/` — Trading strategies (Batch 2)
- `predictor/` — ML predictor models (Batch 2)
- `microstructure/` — Order book metrics (Batch 2)
- `liquidity/` — Liquidity analysis (Batch 2)
- `risk/` — Risk gates and clamps (Batch 1)
- `portfolio/` — Position tracking (Batch 2)
- `execution/` — Order execution (Batch 2, paper-only)
- `models/` — ML model definitions (Batch 2)
- `research/` — Model research and experimentation (Batch 2)
- `optimizer/` — Parameter optimization (Batch 2)
- `backtest/` — Historical backtesting (Batch 2)
- `monitoring/` — Runtime monitoring (Batch 2)
- `telegram/` — Alert notifications (Batch 2)
- `self_healing/` — Auto-recovery (Batch 2)
- `watchdog/` — Health surveillance (Batch 2)
- `database/` — SQLite + WAL + migrations (Batch 1)
- `security/` — Secrets and access control (Batch 1)
- `tests/` — Comprehensive test suite (Batch 1)
- `scripts/` — Operational scripts (Batch 1)
- `docker/` — Containerization (Batch 3)
- `deploy/` — Deployment pipelines (Batch 3)

## Data Flow
1. Candle data ingest -> `database.py` validation -> `candles` table
2. Feature extraction -> signal generation
3. Regime estimation -> 6-state mapping (CRISIS/HIGH_VOLATILITY/CHOP/MEAN_REVERSION/BREAKOUT/TREND)
4. Risk gate evaluation -> OK/STALE/UNKNOWN outcome
5. Outcome -> action (TRADE/WAIT/CASH/UNKNOWN)
6. Action -> execution or WAIT

## Regime Mapping (Batch 2, design documented)
- 3-state Gaussian HMM -> mapped to 6 operational regimes
- ADX / EMA slope / volatility + market rules determine mapping
- Explicit distinction must remain in code and documentation

## Fail-Closed Principle
- Every component degrades to WAIT / UNKNOWN / DISABLED rather than inventing a confident trading decision.
- Missing/unreliable features -> UNKNOWN, never silently converted to zero or positive signal.

## Deployment
- Paper-trading only until explicit governance changes state.
- Exchanges: Bybit > Binance > OKX with failover.
- Default timeframes: 4h macro, 1h trend, 15m signal, 5m entry.