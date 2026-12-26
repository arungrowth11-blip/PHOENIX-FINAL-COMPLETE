from dataclasses import replace

import pytest

from app.config import Settings
from app.db import Database
from app.paper.portfolio import PaperPortfolio, RiskRejected


def test_paper_open_and_close_persist_fees_and_pnl(tmp_path):
    config = replace(Settings(), paper_equity_usdt=10000, max_risk_per_trade_pct=0.5,
                     max_portfolio_risk_pct=1.5, max_position_size_pct=10)
    portfolio = PaperPortfolio(Database(tmp_path / "paper.sqlite3"), config)
    result = portfolio.open_from_signal(symbol="BTCUSDT", exchange="OKX_LINEAR_SWAP",
                                        side="LONG", entry_price=50000, atr_abs=250)
    position = result["position"]
    assert position["status"] == "OPEN"
    assert position["quantity"] > 0
    assert position["stop_price"] < position["entry_price"] < position["target_price"]
    assert result["account"]["live_orders"] == 0
    closed = portfolio.close_position(position["position_id"], 51000)
    assert closed["status"] == "CLOSED"
    assert closed["position"]["net_pnl"] > 0
    assert portfolio.account()["realized_pnl"] == pytest.approx(closed["account"]["realized_pnl"])


def test_duplicate_position_and_portfolio_risk_limits_fail_closed(tmp_path):
    config = replace(Settings(), paper_equity_usdt=10000, max_open_positions=1)
    portfolio = PaperPortfolio(Database(tmp_path / "limits.sqlite3"), config)
    portfolio.open_from_signal(symbol="BTCUSDT", exchange="BYBIT_LINEAR",
                               side="LONG", entry_price=50000, atr_abs=200)
    with pytest.raises(RiskRejected, match="already open"):
        portfolio.open_from_signal(symbol="BTCUSDT", exchange="BYBIT_LINEAR",
                                   side="LONG", entry_price=50000, atr_abs=200)
    with pytest.raises(RiskRejected, match="maximum open"):
        portfolio.open_from_signal(symbol="ETHUSDT", exchange="BYBIT_LINEAR",
                                   side="LONG", entry_price=3000, atr_abs=20)


def test_invalid_stop_geometry_rejected(tmp_path):
    portfolio = PaperPortfolio(Database(tmp_path / "invalid.sqlite3"), replace(Settings()))
    with pytest.raises(RiskRejected, match="invalid side"):
        portfolio.open_from_signal(symbol="BTCUSDT", exchange="OKX_LINEAR_SWAP",
                                   side="FLAT", entry_price=50000, atr_abs=100)


def test_utc_daily_loss_gate_uses_persisted_day_start_equity(tmp_path):
    config = replace(Settings(), paper_equity_usdt=10000, max_daily_loss_pct=0.5,
                     max_position_size_pct=10, max_risk_per_trade_pct=1.0,
                     max_portfolio_risk_pct=5.0)
    database = Database(tmp_path / "daily-loss.sqlite3")
    portfolio = PaperPortfolio(database, config)
    position = portfolio.open_from_signal(symbol="BTCUSDT", exchange="OKX_LINEAR_SWAP",
                                           side="LONG", entry_price=50000, atr_abs=100)["position"]
    portfolio.close_position(position["position_id"], 44000, reason="TEST_LOSS")
    account = portfolio.account()
    assert account["daily_pnl"] < -account["daily_loss_limit_usdt"]
    with pytest.raises(RiskRejected, match="daily loss limit"):
        portfolio.open_from_signal(symbol="ETHUSDT", exchange="OKX_LINEAR_SWAP",
                                   side="LONG", entry_price=3000, atr_abs=20)


def test_daily_equity_baseline_survives_portfolio_restart(tmp_path):
    config = replace(Settings(), paper_equity_usdt=10000)
    database = Database(tmp_path / "daily-persist.sqlite3")
    first = PaperPortfolio(database, config)
    baseline = first.account()["daily_start_equity"]
    second = PaperPortfolio(database, config)
    assert second.account()["daily_start_equity"] == pytest.approx(baseline)


def test_mark_triggers_simulated_stop_with_adverse_exit_slippage(tmp_path):
    config = replace(Settings(), paper_equity_usdt=10000)
    portfolio = PaperPortfolio(Database(tmp_path / "stop-trigger.sqlite3"), config)
    opened = portfolio.open_from_signal(symbol="BTCUSDT", exchange="OKX_LINEAR_SWAP",
                                        side="LONG", entry_price=50000, atr_abs=100)
    pos = opened["position"]
    stopped = portfolio.mark_or_close(pos["position_id"], pos["stop_price"] - 1,
                                      bid=pos["stop_price"] - 1, ask=pos["stop_price"] + 1)
    assert stopped["status"] == "CLOSED"
    assert stopped["reason"] == "STOP_TRIGGERED"
    assert stopped["position"]["exit_price"] < pos["stop_price"]
    assert stopped["account"]["live_orders"] == 0


def test_daily_loss_limit_scales_from_persisted_utc_day_equity(tmp_path):
    """A changed account equity must not leave the daily loss gate tied to seed equity."""
    from datetime import datetime, timezone
    config = replace(Settings(), paper_equity_usdt=10000, max_daily_loss_pct=0.5)
    database = Database(tmp_path / "daily-baseline-scale.sqlite3")
    portfolio = PaperPortfolio(database, config)
    today = datetime.now(timezone.utc).date().isoformat()
    with database.connect() as conn:
        conn.execute("UPDATE paper_daily_snapshots SET starting_equity=?,starting_equity_exact=? WHERE day_utc=?", (20000, "20000", today))
    snapshot = portfolio.account()
    assert snapshot["daily_start_equity"] == pytest.approx(20000)
    assert snapshot["daily_loss_limit_usdt"] == pytest.approx(100)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"entry_price": float("nan"), "atr_abs": 100},
        {"entry_price": float("inf"), "atr_abs": 100},
        {"entry_price": 50000, "atr_abs": float("nan")},
        {"entry_price": 50000, "atr_abs": float("inf")},
        {"entry_price": 50000, "atr_abs": 100, "slippage_bps": float("nan")},
    ],
)
def test_non_finite_paper_open_inputs_are_rejected(tmp_path, kwargs):
    portfolio = PaperPortfolio(Database(tmp_path / "non-finite-open.sqlite3"), replace(Settings()))
    values = {"entry_price": 50000, "atr_abs": 100}
    values.update(kwargs)
    with pytest.raises(RiskRejected):
        portfolio.open_from_signal(symbol="BTCUSDT", exchange="OKX_LINEAR_SWAP", side="LONG", **values)


def test_non_finite_marks_and_crossed_quotes_are_rejected(tmp_path):
    portfolio = PaperPortfolio(Database(tmp_path / "invalid-mark.sqlite3"), replace(Settings()))
    opened = portfolio.open_from_signal(symbol="BTCUSDT", exchange="OKX_LINEAR_SWAP",
                                        side="LONG", entry_price=50000, atr_abs=100)
    position_id = opened["position"]["position_id"]
    with pytest.raises(RiskRejected, match="finite"):
        portfolio.mark_or_close(position_id, float("nan"))
    with pytest.raises(RiskRejected, match="finite"):
        portfolio.mark_or_close(position_id, 50000, bid=float("inf"), ask=50001)
    with pytest.raises(RiskRejected, match="crossed"):
        portfolio.mark_or_close(position_id, 50000, bid=50002, ask=50001)
    with pytest.raises(RiskRejected, match="finite"):
        portfolio.close_position(position_id, float("nan"))
    assert portfolio.get_position(position_id)["status"] == "OPEN"


def test_peak_equity_drawdown_persists_and_blocks_new_positions(tmp_path):
    config = replace(Settings(), paper_equity_usdt=10000, max_drawdown_pct=5.0,
                     max_daily_loss_pct=5.0, max_risk_per_trade_pct=1.0,
                     max_position_size_pct=20.0, max_portfolio_risk_pct=10.0)
    database = Database(tmp_path / "drawdown.sqlite3")
    portfolio = PaperPortfolio(database, config)
    opened = portfolio.open_from_signal(symbol="BTCUSDT", exchange="OKX_LINEAR_SWAP",
                                        side="LONG", entry_price=50000, atr_abs=100)
    portfolio.close_position(opened["position"]["position_id"], 30000, reason="TEST_DRAWDOWN")
    account = portfolio.account()
    assert account["peak_equity"] == pytest.approx(10000)
    assert account["drawdown_pct"] >= 5.0
    assert account["drawdown_limit_reached"] is True
    restarted = PaperPortfolio(database, config)
    assert restarted.account()["drawdown_pct"] == pytest.approx(account["drawdown_pct"])
    with pytest.raises(RiskRejected, match="maximum drawdown"):
        restarted.open_from_signal(symbol="ETHUSDT", exchange="OKX_LINEAR_SWAP",
                                   side="LONG", entry_price=3000, atr_abs=20)


def test_drawdown_circuit_breaker_flattens_open_paper_position(tmp_path):
    config=replace(
        Settings(),paper_equity_usdt=10000,max_risk_per_trade_pct=1.0,
        max_portfolio_risk_pct=5.0,max_position_size_pct=100.0,
        max_daily_loss_pct=5.0,max_drawdown_pct=0.01,
    )
    portfolio=PaperPortfolio(Database(tmp_path/"forced-drawdown.sqlite3"),config)
    opened=portfolio.open_from_signal(
        symbol="BTCUSDT",exchange="OKX_LINEAR_SWAP",side="LONG",
        entry_price=50000,atr_abs=100,
    )
    position=opened["position"]
    marked=portfolio.mark_or_close(
        position["position_id"],49980,bid=49980,ask=49981,
        market_price_exact="49980.00",bid_exact="49980.00",ask_exact="49981.00",
    )
    assert marked["status"]=="CLOSED"
    assert marked["reason"]=="MAX_DRAWDOWN_BREACH"
    assert marked["position"]["status"]=="CLOSED"
    assert marked["account"]["drawdown_limit_reached"] is True


def test_daily_loss_circuit_breaker_flattens_open_paper_position(tmp_path):
    config=replace(
        Settings(),paper_equity_usdt=10000,max_risk_per_trade_pct=1.0,
        max_portfolio_risk_pct=5.0,max_position_size_pct=100.0,
        max_daily_loss_pct=0.01,max_drawdown_pct=5.0,
    )
    portfolio=PaperPortfolio(Database(tmp_path/"forced-daily-loss.sqlite3"),config)
    opened=portfolio.open_from_signal(
        symbol="BTCUSDT",exchange="OKX_LINEAR_SWAP",side="LONG",
        entry_price=50000,atr_abs=100,
    )
    position=opened["position"]
    marked=portfolio.mark_or_close(
        position["position_id"],49980,bid=49980,ask=49981,
        market_price_exact="49980.00",bid_exact="49980.00",ask_exact="49981.00",
    )
    assert marked["status"]=="CLOSED"
    assert marked["reason"]=="MAX_DAILY_LOSS_BREACH"
    assert marked["position"]["status"]=="CLOSED"
