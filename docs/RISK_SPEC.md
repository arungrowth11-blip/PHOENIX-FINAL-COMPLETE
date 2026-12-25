# Risk Specification (Batch 1)

## Overview
Risk controls have priority over signal generation. All sizing must have hard clamps. Kelly must be fractional and bounded. CVaR, drawdown, correlation, liquidity, volatility and portfolio heat must be enforced through deterministic risk gates.

## Batch-1 Risk Gates (enforced via config validation)

| Gate | Variable | Type | Bounds | Source |
|------|----------|------|--------|--------|
| Max position size | `RISK_MAX_POSITION_PCT` | float | (0, 50] | `config.py` |
| Max daily loss | `RISK_MAX_DAILY_LOSS_PCT` | float | (0, 90] | `config.py` |
| Kelly fraction | `RISK_KELLY_FRACTION` | float | (0, 1] | `config.py` |
| CVaR confidence | `RISK_CVAR_CONFIDENCE` | float | (0.5, 0.999] | `config.py` |

## Fail-Closed Behavior
- Any missing or unreliablesignal feature must return **UNKNOWN**, not zero or positive.
- If a risk gate cannot be validated, the system must degrade to `WAIT`/`UNKNOWN` rather than proceed.
- Configuration errors raise `SettingsError` and halt initialization.

## Implementation Notes
- All risk values are validated in `config.py:_validate()` with hard clamps via `_parse_float()`.
- Kelly fraction is fractional (bounded 0.01–1.0) and never used to manufacture a signal.
- CVaR is referenced in spec; full computation is Batch 2.