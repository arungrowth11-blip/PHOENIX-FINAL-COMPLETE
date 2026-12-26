from app.exchange.resilience import ExchangeCircuitBreakers


def test_three_final_scan_failures_open_five_minute_circuit():
    circuits = ExchangeCircuitBreakers()
    for now in (1.0, 2.0):
        circuits.record_failure("BYBIT", now)
        assert circuits.can_attempt("BYBIT", now)[0]
    circuits.record_failure("BYBIT", 3.0)
    allowed, remaining = circuits.can_attempt("BYBIT", 4.0)
    assert not allowed
    assert remaining == 299.0


def test_circuit_resets_after_cooldown_or_success_without_affecting_other_exchange():
    circuits = ExchangeCircuitBreakers()
    for now in (1.0, 2.0, 3.0):
        circuits.record_failure("BYBIT", now)
    circuits.record_failure("OKX", 3.0)
    circuits.record_success("BYBIT")
    assert circuits.can_attempt("BYBIT", 4.0) == (True, 0.0)
    assert circuits.can_attempt("OKX", 4.0) == (True, 0.0)
    circuits.record_failure("OKX", 4.0)
    assert circuits.can_attempt("OKX", 5.0)[0]


def test_expired_circuit_clears_failure_counter():
    circuits = ExchangeCircuitBreakers()
    for now in (10.0, 11.0, 12.0):
        circuits.record_failure("BINANCE", now)
    assert not circuits.can_attempt("BINANCE", 13.0)[0]
    assert circuits.can_attempt("BINANCE", 312.0) == (True, 0.0)
    circuits.record_failure("BINANCE", 313.0)
    assert circuits.can_attempt("BINANCE", 314.0)[0]
