#!/usr/bin/env python3
"""Run one read-only PHOENIX public-market-data scan."""
from __future__ import annotations
import argparse
import asyncio
import json
from runtime.decision import DecisionScanner

def main() -> int:
    parser = argparse.ArgumentParser(description="PHOENIX read-only signal scan; no orders are sent.")
    parser.add_argument("--equity", type=float, default=10000.0)
    parser.add_argument("--symbols", type=int, default=5)
    args = parser.parse_args()
    try:
        report = asyncio.run(DecisionScanner(equity_usdt=args.equity, max_symbols=args.symbols).run_once())
    except (ValueError, RuntimeError) as exc:
        print(json.dumps({"state": "CONFIGURATION_ERROR", "reason": str(exc)}))
        return 2
    print(json.dumps(report.to_dict(), indent=2, allow_nan=False))
    return 0 if report.state == "SCAN_COMPLETE" else 1

if __name__ == "__main__":
    raise SystemExit(main())
