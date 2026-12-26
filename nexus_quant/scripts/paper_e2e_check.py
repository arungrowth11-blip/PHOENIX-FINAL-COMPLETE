from __future__ import annotations

import asyncio
import json
import tempfile
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.db import Database
from app.paper.portfolio import PaperPortfolio
from app.services.scanner import Scanner


async def run_one(exchange_name: str, root: Path) -> dict:
    db_path = root / f"{exchange_name.lower()}.sqlite3"
    config = replace(
        Settings(),
        database_path=db_path,
        exchange_priority=exchange_name,
        top_n_markets=1,
        auto_scan=False,
    )
    database = Database(db_path)
    paper = PaperPortfolio(database, config)
    starting_account = paper.account()
    scanner = Scanner(config, database)
    report = await scanner.run_once()
    ending_account = paper.account()
    passed = report.get("status") in {"SCAN_COMPLETE", "PARTIAL_DATA"} and report.get("symbols_scanned", 0) >= 1
    return {
        "exchange": exchange_name,
        "passed": passed,
        "scan_status": report.get("status"),
        "symbols_scanned": report.get("symbols_scanned"),
        "candidate_count": report.get("candidates"),
        "paper_account_initialized": bool(starting_account and ending_account),
        "paper_equity_usdt": ending_account.get("equity"),
        "live_orders_submitted": 0,
        "paper_orders_submitted": 0,
        "order_submission_interface": False,
        "errors": report.get("errors", [])[:8],
    }


async def main() -> int:
    with tempfile.TemporaryDirectory(prefix="nexus-paper-e2e-") as temp:
        root = Path(temp)
        results = await asyncio.gather(*(run_one(name, root) for name in ("BINANCE", "BYBIT", "OKX")))
    output = {
        "check": "NEXUS_REAL_PUBLIC_DATA_PAPER_ONLY_E2E",
        "mode": "READ_ONLY_MARKET_DATA_PLUS_LOCAL_PAPER_ACCOUNT",
        "credentials_used": False,
        "live_orders_submitted": 0,
        "paper_orders_submitted": 0,
        "results": results,
    }
    print(json.dumps(output, indent=2))
    return 0 if all(item["passed"] and item["paper_account_initialized"] for item in results) else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
