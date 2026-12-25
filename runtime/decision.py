"""Fail-closed, read-only market-to-decision pipeline.

Only public market-data methods are used. This module has no broker, order,
credential, or execution dependency. A candidate is never an order.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from core.config import get_settings
from core.outcomes import Outcome
from data.validator import validate_ticker
from exchange import ExchangeName
from exchange.candles import confirm_candle, validate_candle_list
from exchange.failover import EXCHANGE_PRIORITY, FailoverManager
from exchange.universe import ExchangeUniverse
from features.indicators import build_feature_snapshot, ema
from features.multi_timeframe import MultiTimeframeContext, TimeframeEvidence
from liquidity.depth import LiquidityProfile
from liquidity.gates import LiquidityState, liquidity_gate
from regime.hmm_estimator import HMMEstimator
from regime.regime_engine import RegimeEngine
from risk.gates import risk_gate
from strategies.trend_momentum import SignalDirection, generate_trend_signal

TFS = ("4h", "1h", "15m", "5m")
SECONDS = {"4h": 14400, "1h": 3600, "15m": 900, "5m": 300}
MIN_BARS = 60


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _adx(high: Sequence[float], low: Sequence[float], close: Sequence[float], period: int = 14) -> float:
    if not (len(high) == len(low) == len(close)) or len(close) < 2 * period + 1:
        raise ValueError("ADX history insufficient")
    tr, plus, minus = [], [], []
    for i in range(1, len(close)):
        up, down = high[i] - high[i - 1], low[i - 1] - low[i]
        tr.append(max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1])))
        plus.append(up if up > down and up > 0 else 0.0)
        minus.append(down if down > up and down > 0 else 0.0)
    st, sp, sm = sum(tr[:period]), sum(plus[:period]), sum(minus[:period])
    dx = []
    for i in range(period - 1, len(tr)):
        if i >= period:
            st += tr[i] - st / period
            sp += plus[i] - sp / period
            sm += minus[i] - sm / period
        pdi, mdi = (100 * sp / st, 100 * sm / st) if st > 0 else (0.0, 0.0)
        dx.append(0.0 if pdi + mdi == 0 else 100 * abs(pdi - mdi) / (pdi + mdi))
    if len(dx) < period:
        raise ValueError("ADX warm-up insufficient")
    value = sum(dx[:period]) / period
    for item in dx[period:]:
        value = ((period - 1) * value + item) / period
    if not math.isfinite(value):
        raise ValueError("ADX non-finite")
    return value


@dataclass(frozen=True, slots=True)
class ScanDecision:
    symbol: str
    exchange: str
    state: str
    direction: str
    regime: str
    confidence: float
    entry_reference: float | None
    stop_reference: float | None
    target_reference: float | None
    quantity: float
    spread_pct: float | None
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ScanReport:
    state: str
    execution_mode: str
    exchange: str | None
    as_of_utc: str | None
    symbols_scanned: int
    decisions: tuple[ScanDecision, ...]
    live_orders_submitted: int = 0
    paper_orders_submitted: int = 0
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DecisionScanner:
    """One read-only scan. It never submits paper or live orders."""

    def __init__(self, manager: FailoverManager | None = None, *, equity_usdt: float = 10_000.0, max_symbols: int = 5) -> None:
        settings = get_settings()
        if settings.LIVE_TRADING_ENABLED or not settings.PAPER_TRADING_ENABLED:
            raise RuntimeError("PHOENIX safety settings reject this runtime")
        if not math.isfinite(equity_usdt) or equity_usdt <= 0:
            raise ValueError("equity_usdt must be finite and positive")
        if isinstance(max_symbols, bool) or not 1 <= max_symbols <= 25:
            raise ValueError("max_symbols must be between 1 and 25")
        self.manager = manager or FailoverManager()
        self.equity = float(equity_usdt)
        self.max_symbols = max_symbols
        self.regime_engine = RegimeEngine()

    async def run_once(self) -> ScanReport:
        failures = []
        for exchange in EXCHANGE_PRIORITY:
            adapter = self.manager.adapters[exchange]
            if not adapter.can_request():
                failures.append(f"{exchange.value}:cooldown")
                continue
            server_time = _number(await adapter.get_server_time())
            if server_time is None or server_time <= 0:
                failures.append(f"{exchange.value}:server_time_unavailable")
                continue
            tickers, instruments = await adapter.get_tickers(), await adapter.get_instruments()
            if not isinstance(tickers, Mapping) or not tickers:
                failures.append(f"{exchange.value}:tickers_unavailable")
                continue
            if not isinstance(instruments, Mapping) or not instruments:
                failures.append(f"{exchange.value}:instrument_metadata_unavailable")
                continue
            markets = await self._eligible_markets(adapter, tickers, instruments, server_time)
            symbols = ExchangeUniverse(exchange, ttl_seconds=1, universe_size=self.max_symbols).get_universe(markets).symbols
            if not symbols:
                failures.append(f"{exchange.value}:no_eligible_usdt_perpetuals")
                continue
            decisions = []
            for symbol in symbols:
                decisions.append(await self._analyse(exchange, adapter, symbol, markets[symbol], server_time))
            return ScanReport("SCAN_COMPLETE", "READ_ONLY_SIGNAL_SCAN", exchange.value, _utc(server_time), len(decisions), tuple(decisions), reasons=("candidate_is_not_an_order", "scanner_has_no_execution_interface"))
        return ScanReport("DATA_UNAVAILABLE", "READ_ONLY_SIGNAL_SCAN", None, None, 0, (), reasons=tuple(failures) or ("no_exchange_available",))

    async def _eligible_markets(self, adapter: Any, tickers: Mapping[str, Any], instruments: Mapping[str, Any], now: float) -> dict[str, dict[str, Any]]:
        shortlist = []
        for symbol, ticker in tickers.items():
            meta = instruments.get(symbol) if isinstance(instruments, Mapping) else None
            if not isinstance(symbol, str) or not isinstance(ticker, Mapping) or not isinstance(meta, Mapping):
                continue
            status = str(meta.get("status", "")).upper()
            contract = str(meta.get("contract_type", "")).upper()
            quote = str(meta.get("quote_asset") or meta.get("quote_coin") or meta.get("settle_coin") or meta.get("margin_asset") or "").upper()
            volume, price, stamp = (_number(ticker.get(k)) for k in ("quote_volume_usdt_24h", "last_price", "exchange_timestamp"))
            if status != "TRADING" or "PERPETUAL" not in contract or quote != "USDT":
                continue
            if volume is None or volume < 50_000_000 or price is None or validate_ticker({"last": price}) is not Outcome.OK:
                continue
            if stamp is None or stamp > now + 5 or now - stamp > 120:
                continue
            shortlist.append((symbol, dict(ticker), volume))
        shortlist.sort(key=lambda x: (-x[2], x[0]))
        eligible = {}
        # Request authoritative OI only for top-volume names where ticker OI is absent.
        for symbol, ticker, _ in shortlist[: self.max_symbols * 4]:
            oi = _number(ticker.get("open_interest_usdt"))
            if oi is None:
                payload = await adapter.get_open_interest(symbol)
                if isinstance(payload, Mapping):
                    oi = _number(payload.get("open_interest_usdt"))
                    stamp = _number(payload.get("valuation_timestamp", payload.get("exchange_timestamp")))
                    if stamp is not None and (stamp > now + 5 or now - stamp > 900):
                        oi = None
            if oi is None or oi < 10_000_000:
                continue
            ticker.update({"open_interest_usdt": oi, "canonical_status": "TRADING", "canonical_quote_asset": "USDT", "canonical_contract_type": "PERPETUAL"})
            eligible[symbol] = ticker
        return eligible

    async def _analyse(self, exchange: ExchangeName, adapter: Any, symbol: str, ticker: Mapping[str, Any], now: float) -> ScanDecision:
        try:
            candles, snaps, ev = {}, {}, {}
            for tf in TFS:
                raw = await adapter.get_ohlcv(symbol, tf)
                rows = self._closed_candles(raw, tf, now)
                candles[tf] = rows
                snap = build_feature_snapshot(rows)
                snaps[tf] = snap
                fast, slow = snap.ema_fast, snap.ema_slow
                bias = 1 if fast > slow and snap.close >= fast else -1 if fast < slow and snap.close <= fast else 0
                ev[tf] = TimeframeEvidence(tf, datetime.fromtimestamp(rows[-1]["close_time"], timezone.utc), bias, min(1.0, abs(fast - slow) / max(snap.atr, 1e-12)), True)

            context = MultiTimeframeContext(ev["4h"], ev["1h"], ev["15m"], ev["5m"])
            regime = self._regime(candles["4h"])
            signal = generate_trend_signal(symbol, context, regime.regime, snaps["15m"].rsi)
            if signal.direction not in (SignalDirection.LONG, SignalDirection.SHORT):
                return self._wait(symbol, exchange, signal.direction.value, regime.regime.value, signal.confidence, *signal.reasons)

            bid, ask = _number(ticker.get("bid_price")), _number(ticker.get("ask_price"))
            if bid is None or ask is None or bid <= 0 or ask < bid:
                return self._wait(symbol, exchange, signal.direction.value, regime.regime.value, signal.confidence, "valid_best_bid_ask_unavailable")
            liquidity = liquidity_gate(LiquidityProfile(bid=bid, ask=ask))
            if liquidity in (LiquidityState.UNKNOWN, LiquidityState.INSUFFICIENT):
                return self._wait(symbol, exchange, signal.direction.value, regime.regime.value, signal.confidence, f"liquidity_{liquidity.name.lower()}")

            entry = ask if signal.direction is SignalDirection.LONG else bid
            stop_distance, target_distance = 1.5 * snaps["4h"].atr, 3.0 * snaps["4h"].atr
            stop = entry - stop_distance if signal.direction is SignalDirection.LONG else entry + stop_distance
            target = entry + target_distance if signal.direction is SignalDirection.LONG else entry - target_distance
            if min(entry, stop, target) <= 0:
                return self._wait(symbol, exchange, signal.direction.value, regime.regime.value, signal.confidence, "invalid_stop_target_geometry")

            returns = self._returns(candles["4h"])
            gate = risk_gate(equity=self.equity, peak_equity=self.equity, entry_price=entry, stop_price=stop, returns=returns, risk_per_trade_pct=0.5, max_position_pct=5.0, max_drawdown_pct=10.0, max_cvar_pct=3.0, cvar_confidence=0.95, max_leverage=1.0)
            if not gate.allowed:
                return self._wait(symbol, exchange, signal.direction.value, regime.regime.value, signal.confidence, *gate.reasons)
            quantity = gate.quantity * (0.5 if liquidity is LiquidityState.POOR else 1.0)
            reasons = ["confirmed_4h_1h_15m_5m_alignment", "hmm_and_rule_regime_confirmed", "market_return_cvar_proxy_passed", "max_1x_leverage_and_5pct_notional_cap", "candidate_only_no_order_submission"]
            if liquidity is LiquidityState.POOR:
                reasons.append("poor_liquidity_size_reduced_50pct")
            spread = (ask - bid) / ((ask + bid) / 2.0)
            return ScanDecision(symbol, exchange.value, "CANDIDATE_ONLY", signal.direction.value, regime.regime.value, signal.confidence, entry, stop, target, quantity, spread, tuple(reasons))
        except (ValueError, RuntimeError, TypeError, OverflowError):
            return self._wait(symbol, exchange, "UNKNOWN", "UNKNOWN", 0.0, "data_or_model_rejected")

    @staticmethod
    def _closed_candles(raw: Any, timeframe: str, now: float) -> list[dict[str, Any]]:
        if not isinstance(raw, list) or not raw:
            raise ValueError("candles unavailable")
        good, bad = validate_candle_list(raw)
        if bad or len(good) < MIN_BARS:
            raise ValueError("invalid or insufficient candle history")
        seconds = SECONDS[timeframe]
        for a, b in zip(good, good[1:]):
            if abs((b.open_time - a.open_time) - seconds) > 1:
                raise ValueError("candle gap")
        closed = [c for c in good if confirm_candle(c, now, 5.0)]
        if len(closed) < MIN_BARS or now - closed[-1].close_time > 2 * seconds or now < closed[-1].close_time - 1:
            raise ValueError("unconfirmed or stale candles")
        return [{"open_time": c.open_time, "close_time": c.close_time, "timestamp": _utc(c.open_time), "open": c.open, "high": c.high, "low": c.low, "close": c.close, "volume": c.volume, "confirmed": True} for c in closed]

    def _regime(self, rows: Sequence[Mapping[str, Any]]) -> Any:
        closes, highs, lows = ([float(r[k]) for r in rows] for k in ("close", "high", "low"))
        returns = self._returns(rows)
        hmm = HMMEstimator(max_iter=100).fit(returns)
        if not hmm.converged:
            raise ValueError("HMM did not converge")
        hidden = hmm.current_state(returns)
        current_vol, base_vol = math.sqrt(statistics.variance(returns[-20:])), math.sqrt(statistics.variance(returns))
        if base_vol <= 0:
            raise ValueError("volatility baseline unavailable")
        fast = ema(closes, 8)
        return self.regime_engine.classify(adx=_adx(highs, lows, closes), ema_slope_pct=(fast[-1] / fast[-6] - 1) * 100, volatility=current_vol, baseline_volatility=base_vol, hidden_state=hidden, breakout_confirmed=closes[-1] > max(highs[-21:-1]) or closes[-1] < min(lows[-21:-1]))

    @staticmethod
    def _returns(rows: Sequence[Mapping[str, Any]]) -> list[float]:
        closes = [float(r["close"]) for r in rows]
        result = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
        if len(result) < 30 or not all(math.isfinite(x) for x in result):
            raise ValueError("market return history insufficient")
        return result

    @staticmethod
    def _wait(symbol: str, exchange: ExchangeName, direction: str, regime: str, confidence: float, *reasons: str) -> ScanDecision:
        return ScanDecision(symbol, exchange.value, "WAIT", direction, regime, confidence, None, None, None, 0.0, None, tuple(reasons) or ("evidence_incomplete",))
