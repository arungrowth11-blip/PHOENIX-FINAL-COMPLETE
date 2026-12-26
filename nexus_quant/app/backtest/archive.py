from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any

from app.derivatives.models import FundingEvent, InstrumentSpec, MaintenanceTier
from app.market_data.models import Candle, Market
from app.market_data.validation import DataValidationError, validate_candles


class HistoricalDataError(RuntimeError):
    pass


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


@dataclass(frozen=True, slots=True)
class HistoricalDataset:
    dataset_id: str
    exchange: str
    captured_at: str
    start_ms: int
    end_ms: int
    market: Market
    instrument: InstrumentSpec
    tiers: tuple[MaintenanceTier, ...]
    candles: dict[str, tuple[Candle, ...]]
    mark_candles: tuple[Candle, ...]
    funding_events: tuple[FundingEvent, ...]
    source: str = "LIVE_PUBLIC_EXCHANGE_DATA"


def create_archive(dataset: HistoricalDataset, path: Path) -> Path:
    if dataset.source != "LIVE_PUBLIC_EXCHANGE_DATA":
        raise HistoricalDataError("Only actual public exchange data can be written as a live historical dataset")
    if dataset.start_ms <= 0 or dataset.end_ms <= dataset.start_ms:
        raise HistoricalDataError("Historical dataset range is invalid")
    if not {"4h", "1h", "30m"} <= set(dataset.candles):
        raise HistoricalDataError("Dataset must contain 4h, 1h and 30m traded-price candles")
    if not dataset.mark_candles:
        raise HistoricalDataError("Historical mark-price candles are required for liquidation replay")
    if not dataset.tiers:
        raise HistoricalDataError("Exchange maintenance tiers are required")

    entries: dict[str, bytes] = {
        "market.json": _json_bytes(dataset.market.to_dict()),
        "instrument.json": _json_bytes(dataset.instrument.to_dict()),
        "tiers.json": _json_bytes([{
            "exchange": item.exchange, "exchange_symbol": item.exchange_symbol,
            "tier_id": item.tier_id, "maximum_notional": str(item.maximum_notional),
            "maintenance_rate": str(item.maintenance_rate),
            "maintenance_deduction": str(item.maintenance_deduction),
            "maximum_leverage": str(item.maximum_leverage),
            "source_timestamp_ms": item.source_timestamp_ms, "source": item.source,
            "maximum_contracts": str(item.maximum_contracts) if item.maximum_contracts is not None else None,
        } for item in dataset.tiers]),
        "funding.json": _json_bytes([{
            "exchange": item.exchange, "exchange_symbol": item.exchange_symbol,
            "funding_time_ms": item.funding_time_ms, "funding_rate": str(item.funding_rate),
            "mark_price": str(item.mark_price) if item.mark_price is not None else None,
            "source": item.source,
        } for item in dataset.funding_events]),
        "mark_30m.json": _json_bytes([item.to_dict() for item in dataset.mark_candles]),
    }
    counts: dict[str, int] = {}
    for timeframe, rows in dataset.candles.items():
        entries[f"candles_{timeframe}.json"] = _json_bytes([item.to_dict() for item in rows])
        counts[timeframe] = len(rows)
    files = {
        name: {"sha256": _sha256(payload), "size_bytes": len(payload)}
        for name, payload in sorted(entries.items())
    }
    manifest = {
        "format": "NEXUS_HISTORICAL_MARKET_DATA_V1",
        "source": dataset.source,
        "dataset_id": dataset.dataset_id,
        "exchange": dataset.exchange,
        "symbol": dataset.market.symbol,
        "exchange_symbol": dataset.market.exchange_symbol,
        "captured_at": dataset.captured_at,
        "start_ms": dataset.start_ms,
        "end_ms": dataset.end_ms,
        "timeframes": counts,
        "mark_candles_30m": len(dataset.mark_candles),
        "funding_events": len(dataset.funding_events),
        "instrument": dataset.instrument.to_dict(),
        "tier_source": sorted({tier.source for tier in dataset.tiers}),
        "files": files,
        "tier_history_basis": "CURRENT_PUBLIC_TIER_SNAPSHOT_AT_COLLECTION_TIME_NOT_HISTORICAL",
    }
    entries["manifest.json"] = _json_bytes(manifest)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, payload in sorted(entries.items()):
            archive.writestr(name, payload)
    with zipfile.ZipFile(path, "r") as archive:
        broken = archive.testzip()
        if broken:
            path.unlink(missing_ok=True)
            raise HistoricalDataError(f"Historical dataset ZIP CRC error: {broken}")
    return path


def _candle(row: dict[str, Any]) -> Candle:
    return Candle(
        int(row["open_time_ms"]), int(row["close_time_ms"]),
        float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]),
        float(row["volume"]), float(row["quote_volume"]) if row.get("quote_volume") is not None else None,
        bool(row["confirmed"]),
    )


def load_archive(path: Path) -> HistoricalDataset:
    path = Path(path)
    if not path.is_file():
        raise HistoricalDataError(f"Historical dataset archive not found: {path}")
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or "manifest.json" not in names:
                raise HistoricalDataError("Historical dataset archive has duplicate paths or no manifest")
            manifest = json.loads(archive.read("manifest.json"))
            if manifest.get("format") != "NEXUS_HISTORICAL_MARKET_DATA_V1":
                raise HistoricalDataError("Unsupported historical dataset format")
            if manifest.get("source") != "LIVE_PUBLIC_EXCHANGE_DATA":
                raise HistoricalDataError("Archive does not prove actual public-exchange data provenance")
            declared = manifest.get("files", {})
            if set(names) - {"manifest.json"} != set(declared):
                raise HistoricalDataError("Historical archive file list does not match its manifest")
            payloads: dict[str, bytes] = {}
            for name, record in declared.items():
                safe = PurePosixPath(name)
                if safe.is_absolute() or ".." in safe.parts or len(safe.parts) != 1:
                    raise HistoricalDataError(f"Unsafe historical archive path: {name}")
                payload = archive.read(name)
                if len(payload) != int(record["size_bytes"]) or _sha256(payload) != record["sha256"]:
                    raise HistoricalDataError(f"Historical source checksum mismatch: {name}")
                payloads[name] = payload
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError) as exc:
        if isinstance(exc, HistoricalDataError):
            raise
        raise HistoricalDataError(f"Historical archive is invalid: {exc}") from exc

    def read(name: str):
        try:
            return json.loads(payloads[name])
        except KeyError as exc:
            raise HistoricalDataError(f"Required source file is missing: {name}") from exc

    market_raw = read("market.json")
    market = Market(**market_raw)
    inst_raw = read("instrument.json")
    instrument = InstrumentSpec(
        exchange=inst_raw["exchange"], exchange_symbol=inst_raw["exchange_symbol"],
        canonical_symbol=inst_raw["canonical_symbol"], contract_type=inst_raw["contract_type"],
        settle_currency=inst_raw["settle_currency"],
        base_units_per_contract=Decimal(inst_raw["base_units_per_contract"]),
        price_tick=Decimal(inst_raw["price_tick"]), quantity_step=Decimal(inst_raw["quantity_step"]),
        minimum_quantity=Decimal(inst_raw["minimum_quantity"]),
        minimum_notional=Decimal(inst_raw["minimum_notional"]),
        maximum_quantity=Decimal(inst_raw["maximum_quantity"]) if inst_raw.get("maximum_quantity") else None,
        maximum_leverage=Decimal(inst_raw["maximum_leverage"]) if inst_raw.get("maximum_leverage") else None,
        funding_interval_minutes=inst_raw.get("funding_interval_minutes"),
        source_timestamp_ms=int(inst_raw["source_timestamp_ms"]), source=inst_raw["source"],
    )
    tier_rows = read("tiers.json")
    tiers = tuple(MaintenanceTier(
        exchange=row["exchange"], exchange_symbol=row["exchange_symbol"], tier_id=str(row["tier_id"]),
        maximum_notional=Decimal(row["maximum_notional"]),
        maintenance_rate=Decimal(row["maintenance_rate"]),
        maintenance_deduction=Decimal(row["maintenance_deduction"]),
        maximum_leverage=Decimal(row["maximum_leverage"]),
        source_timestamp_ms=int(row["source_timestamp_ms"]), source=row["source"],
        maximum_contracts=Decimal(row["maximum_contracts"]) if row.get("maximum_contracts") else None,
    ) for row in tier_rows)
    funding_rows = read("funding.json")
    funding = tuple(FundingEvent(
        row["exchange"], row["exchange_symbol"], int(row["funding_time_ms"]),
        Decimal(row["funding_rate"]), Decimal(row["mark_price"]) if row.get("mark_price") else None,
        row["source"],
    ) for row in funding_rows)
    candles = {
        timeframe: tuple(_candle(row) for row in read(f"candles_{timeframe}.json"))
        for timeframe in ("4h", "1h", "30m")
    }
    mark_candles = tuple(_candle(row) for row in read("mark_30m.json"))
    if any(item.mark_price is None or item.mark_price <= 0 for item in funding):
        raise HistoricalDataError("Funding event lacks its exact positive historical mark price")
    funding_times = [item.funding_time_ms for item in funding]
    if funding_times != sorted(set(funding_times)):
        raise HistoricalDataError("Funding events are duplicated or not chronologically ordered")
    if funding_times:
        max_funding_gap_ms = 12 * 60 * 60 * 1000
        if funding_times[0] - int(manifest["start_ms"]) > max_funding_gap_ms:
            raise HistoricalDataError("Funding history starts more than 12 hours after the declared data boundary")
        if int(manifest["end_ms"]) - funding_times[-1] > max_funding_gap_ms:
            raise HistoricalDataError("Funding history ends more than 12 hours before the declared data boundary")
        if any(right - left > max_funding_gap_ms for left, right in zip(funding_times, funding_times[1:])):
            raise HistoricalDataError("Funding history has a gap exceeding 12 hours; complete settlements cannot be assumed")
    if any(ts % 60_000 for ts in funding_times):
        raise HistoricalDataError("Funding timestamp is not aligned to the exact 1m mark candle")
    if any(not (int(manifest["start_ms"]) <= ts <= int(manifest["end_ms"])) for ts in funding_times):
        raise HistoricalDataError("Funding event falls outside the declared dataset window")
    if instrument.canonical_symbol != market.symbol or instrument.exchange != market.exchange:
        raise HistoricalDataError("Instrument contract does not match historical market")
    try:
        for timeframe, rows in candles.items():
            if len(rows) < 60:
                raise HistoricalDataError(f"Insufficient {timeframe} candles for an EMA50 OOS replay")
            interval_ms = {"4h": 14_400_000, "1h": 3_600_000, "30m": 1_800_000}[timeframe]
            for left, right in zip(rows, rows[1:]):
                if right.open_time_ms - left.open_time_ms != interval_ms:
                    raise HistoricalDataError(f"{timeframe} historical data has a gap/duplicate")
            if rows[0].open_time_ms != int(manifest["start_ms"]):
                raise HistoricalDataError(f"{timeframe} history does not start at the exact declared collection boundary")
            expected_last_open = (int(manifest["end_ms"]) // interval_ms) * interval_ms - interval_ms
            expected_last_close = expected_last_open + interval_ms - 1
            if rows[-1].close_time_ms != expected_last_close:
                raise HistoricalDataError(
                    f"{timeframe} history does not reach its latest completed bar at the collection boundary"
                )
            # validate_candles expects the clock immediately after this timeframe's
            # last completed candle, not the requested 30m collection boundary.
            validate_candles(
                rows, timeframe, expected_last_close + 1,
                min_bars=60, max_missing_bars=0
            )
        if len(mark_candles) != len(candles["30m"]):
            raise HistoricalDataError("Historical 30m traded and mark-price bar counts differ")
        validate_candles(mark_candles, "30m", int(manifest["end_ms"]), min_bars=60, max_missing_bars=0)
    except DataValidationError as exc:
        raise HistoricalDataError(f"Historical OHLC/clock validation failed: {exc}") from exc
    trade30 = candles["30m"]
    mark_map = {row.open_time_ms: row for row in mark_candles}
    if any(row.open_time_ms not in mark_map for row in trade30):
        raise HistoricalDataError("Historical 30m trade and mark series are not aligned")
    if instrument.source_timestamp_ms <= 0 or instrument.source.startswith("TEST"):
        raise HistoricalDataError("Historical dataset uses test-only or missing contract specification provenance")
    if any(tier.source_timestamp_ms <= 0 or tier.source.startswith("TEST") for tier in tiers):
        raise HistoricalDataError("Historical dataset uses test-only or missing maintenance tier provenance")
    if len(tiers) == 0:
        raise HistoricalDataError("Historical dataset contains no maintenance tiers")
    return HistoricalDataset(
        str(manifest["dataset_id"]), str(manifest["exchange"]), str(manifest["captured_at"]),
        int(manifest["start_ms"]), int(manifest["end_ms"]), market, instrument, tiers,
        candles, mark_candles, funding,
    )
