from app.backtest.walk_forward import _aggregate_fold_curves, _metrics


def test_aggregate_fold_curve_uses_total_capital_not_resetting_to_one_fold():
    folds = [
        {
            "equity_curve": [
                {"time_ms": 1, "equity": 10_000.0},
                {"time_ms": 2, "equity": 9_500.0},
            ],
            "end_equity_usdt": 9_500.0,
        },
        {
            "equity_curve": [
                {"time_ms": 3, "equity": 10_000.0},
                {"time_ms": 4, "equity": 11_000.0},
            ],
            "end_equity_usdt": 11_000.0,
        },
    ]
    curve = _aggregate_fold_curves(folds, 20_000.0, 10_000.0)
    assert [row["equity"] for row in curve] == [19_500.0, 20_500.0]
    metrics = _metrics([], 20_000.0, 20_500.0, [{"equity": 20_000.0}, *curve])
    assert metrics["max_drawdown_pct"] == 2.5
    assert metrics["net_pnl_usdt"] == 500.0
