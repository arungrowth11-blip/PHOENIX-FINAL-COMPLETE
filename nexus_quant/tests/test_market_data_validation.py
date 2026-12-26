import pytest

from app.market_data.models import Candle
from app.market_data.validation import DataValidationError, validate_candles
from tests.helpers import candles


def test_valid_closed_candles_pass_canonical_validator():
    rows = candles("30m", 60)
    assert len(validate_candles(rows, "30m", rows[-1].close_time_ms + 1)) == 60


def test_unconfirmed_candle_is_rejected():
    rows = candles("30m", 60)
    rows[-1] = Candle(**{**rows[-1].to_dict(), "confirmed": False})
    with pytest.raises(DataValidationError, match="unconfirmed"):
        validate_candles(rows, "30m", rows[-1].close_time_ms + 1)


def test_duplicate_and_out_of_order_timestamps_are_rejected():
    rows = candles("1h", 60)
    rows[40] = rows[39]
    with pytest.raises(DataValidationError, match="duplicate or out-of-order"):
        validate_candles(rows, "1h", rows[-1].close_time_ms + 1)


def test_bad_ohlc_envelope_is_rejected():
    rows = candles("4h", 60)
    old = rows[-1]
    rows[-1] = Candle(old.open_time_ms, old.close_time_ms, old.open, old.close - 5, old.low, old.close,
                      old.volume, old.quote_volume, old.confirmed)
    with pytest.raises(DataValidationError, match="invalid high/low"):
        validate_candles(rows, "4h", rows[-1].close_time_ms + 1)


def test_large_gap_is_rejected():
    rows = candles("30m", 60)
    old = rows[40]
    rows[40] = Candle(old.open_time_ms + 3 * 1_800_000, old.close_time_ms + 3 * 1_800_000,
                      old.open, old.high, old.low, old.close, old.volume, old.quote_volume, old.confirmed)
    with pytest.raises(DataValidationError, match="data gap"):
        validate_candles(rows, "30m", rows[-1].close_time_ms + 1)
