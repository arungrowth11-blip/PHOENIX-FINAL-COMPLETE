from __future__ import annotations
import math
from datetime import datetime, timezone
import pytest
from exchange import ExchangeName
from runtime.decision import DecisionScanner, ScanReport, _adx

def _series(n=80):
    close=[100+i*0.2+math.sin(i/2) for i in range(n)]
    return [x+0.8 for x in close],[x-0.8 for x in close],close

def test_adx_is_finite_and_bounded():
    h,l,c=_series()
    value=_adx(h,l,c)
    assert math.isfinite(value) and 0 <= value <= 100

def test_adx_rejects_short_history():
    h,l,c=_series(20)
    with pytest.raises(ValueError): _adx(h,l,c)

class Offline:
    def can_request(self): return True
    async def get_server_time(self): return datetime.now(timezone.utc).timestamp()
    async def get_tickers(self): return {}
    async def get_instruments(self): return {}

class Manager:
    def __init__(self): self.adapters={name:Offline() for name in ExchangeName}

@pytest.mark.asyncio
async def test_empty_market_data_fails_closed_with_zero_orders():
    report=await DecisionScanner(manager=Manager()).run_once()
    assert isinstance(report,ScanReport)
    assert report.state=="DATA_UNAVAILABLE"
    assert report.live_orders_submitted==0
    assert report.paper_orders_submitted==0
    assert report.decisions==()

def test_scanner_module_has_no_execution_dependency():
    import inspect
    from runtime import decision
    code=inspect.getsource(decision)
    assert "PaperBroker" not in code
    assert "create_order" not in code
    assert "submit_order" not in code
