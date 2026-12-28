from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.db import Database
from app.services.scanner import Scanner


async def run() -> dict:
    root = Path(os.getenv('NEXUS_DATA_DIR', './data')).resolve()
    root.mkdir(parents=True, exist_ok=True)
    db_path = root / 'github-paper-state.sqlite3'
    config = Settings(
        host='127.0.0.1',
        database_path=db_path,
        exchange_priority=os.getenv('EXCHANGE_PRIORITY', 'BINANCE,OKX,BYBIT'),
        top_n_markets=int(os.getenv('TOP_N_MARKETS', '20')),
        auto_scan=False,
    )
    database = Database(db_path)
    scanner = Scanner(config, database)
    report = await scanner.run_once()
    return {
        'mode': 'PUBLIC_DATA_SCAN_ONLY_PAPER_LEDGER_PERSISTED',
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'scan': report,
        'database_path': db_path.name,
        'live_orders_submitted': 0,
        'paper_positions_opened': 0,
        'note': 'This workflow records scan decisions only; it does not automatically open paper positions.',
    }


def main() -> int:
    try:
        report = asyncio.run(run())
        output = Path(os.getenv('NEXUS_REPORT_DIR', './reports')).resolve()
        output.mkdir(parents=True, exist_ok=True)
        target = output / ('github-scan-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '.json')
        target.write_text(json.dumps(report, indent=2, sort_keys=True), encoding='utf-8')
        print(json.dumps({
            'status': report['scan']['status'],
            'exchange': report['scan'].get('exchange'),
            'symbols_requested': report['scan']['symbols_requested'],
            'symbols_scanned': report['scan']['symbols_scanned'],
            'candidates': report['scan']['candidates'],
            'live_orders_submitted': 0,
            'paper_positions_opened': 0,
            'report': str(target),
        }, sort_keys=True))
        return 0 if report['scan']['status'] in {'SCAN_COMPLETE', 'PARTIAL_DATA'} else 2
    except Exception as exc:
        print(json.dumps({'status': 'FAILED', 'error_type': type(exc).__name__, 'message': str(exc)[:240]}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())