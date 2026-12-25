# PHOENIX FINAL — PROJECT INSTRUCTIONS

## Mission

Build PHOENIX FINAL:
Predictive Hybrid Engine for Omni-market Networked Intelligence eXecution.

This is a production-grade crypto perpetual-futures research, signal,
paper-trading, monitoring and self-healing platform.

The system must prioritize:

1. SURVIVAL
2. CAPITAL PRESERVATION
3. RISK CONTROL
4. DATA INTEGRITY
5. SYSTEM RELIABILITY
6. EXECUTION QUALITY
7. EDGE SURVIVAL
8. PROFITABILITY

"No trade", WAIT, CASH and UNKNOWN are valid decisions.

## ABSOLUTE SAFETY

This repository is isolated from existing production systems.

NEVER modify, delete, restart, stop, or reconfigure anything outside:

    /home/phoenix/phoenix-final

NEVER access or read:

    /home/ubuntu/power-crypto-bot/.env
    /home/ubuntu/ManusBot/.env

NEVER modify or stop existing production services.

NEVER use sudo.

NEVER enable live trading.

NEVER add exchange API credentials to this project during development.

NEVER create an automatic paper-to-live path.

PHOENIX must remain PAPER-ONLY until an explicit future governance process
changes that state.

## Existing production systems

The host already contains unrelated production workloads.

Treat all of them as protected infrastructure.

Do not depend on their databases, Redis, ports, environment files,
systemd services, files, processes, or credentials.

## Architecture

Prefer clean interfaces and dependency inversion.

Expected major domains:

core/
config/
agents/
data/
exchange/
features/
regime/
strategies/
predictor/
microstructure/
liquidity/
risk/
portfolio/
execution/
models/
research/
optimizer/
backtest/
monitoring/
telegram/
self_healing/
watchdog/
database/
security/
tests/
scripts/
docker/
deploy/
docs/

## Trading architecture

Default architecture:

- Exchanges: Bybit, Binance, OKX
- Priority: Bybit > Binance > OKX
- Exchange abstraction required
- Failover after repeated exchange failures
- Dynamic top perpetual universe
- Confirmed candles only
- No lookahead bias
- 4h macro
- 1h trend
- 15m signal
- 5m entry
- Minimum warm-up candles required

## Regime architecture

Do NOT describe the system as a six-state HMM.

The intended design is:

- 3-state Gaussian HMM for hidden-state estimation
- ADX / EMA slope / volatility / market rules
- Rule-based mapping into six operational regimes:

  CRISIS
  HIGH_VOLATILITY
  CHOP
  MEAN_REVERSION
  BREAKOUT
  TREND

The distinction must remain explicit in code and documentation.

## Risk

Risk controls have priority over signal generation.

All sizing must have hard clamps.

Kelly must be fractional and bounded.

CVaR, drawdown, correlation, liquidity, volatility and portfolio heat
must be enforced through deterministic risk gates.

A missing or unreliable feature must be UNKNOWN, not silently converted
to zero or a positive signal.

## Data integrity

Never manufacture missing exchange data.

Preserve timestamps and timezone semantics.

Use closed/confirmed candles for decisions.

Validate:

- timestamps
- duplicates
- missing candles
- impossible OHLC relationships
- exchange status
- stale data
- abnormal spreads
- invalid volume
- clock drift

## ML / research

Every model must have:

- version
- feature specification
- training metadata
- validation methodology
- leakage checks
- reproducibility metadata
- performance tracking
- rollback path

No unsupported performance claims.

No claim such as "improves returns X%" unless the repository
contains reproducible evidence supporting it.

## Testing

Every material component requires tests.

Required categories include:

- unit
- integration
- regression
- risk
- data
- exchange
- database
- security
- watchdog
- recovery
- backtest
- ML

Every discovered bug should receive a regression test.

Before declaring a batch complete:

1. syntax/import checks
2. targeted tests
3. full applicable test suite
4. security checks
5. integration checks
6. Git checkpoint
7. written release report

## Self-healing

Required workflow:

detect
diagnose
contain
repair
validate
rollback if needed
recover
report

Self-healing may reduce risk.

Self-healing must NEVER:

- increase risk
- enable live trading
- expose secrets
- modify protected infrastructure
- bypass tests
- bypass rollback controls

## Code quality

Prefer:

- typed Python
- explicit interfaces
- small testable modules
- deterministic calculations
- structured logging
- clear error handling
- bounded retries
- timeouts
- circuit breakers
- graceful degradation

Do not create fake implementations just to satisfy an interface.

Do not hide errors with broad exception swallowing.

Do not silently use fallback values that can create false trading confidence.

## Git

Create meaningful commits at stable checkpoints.

Never push to a remote repository automatically.

Before every checkpoint:

- inspect git diff
- run relevant tests
- run security checks
- document material changes

## Operating rule

When uncertain, STOP and choose the safer state.

A failed component should degrade to:

WAIT / UNKNOWN / DISABLED

rather than inventing a confident trading decision.
