from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from app.backtest.archive import load_archive
from app.backtest.walk_forward import BacktestConfig,run_walk_forward


def main()->int:
    parser=argparse.ArgumentParser(description="Run chronological out-of-sample evaluation on a verified live dataset.")
    parser.add_argument("archive",type=Path)
    parser.add_argument("--training-days",type=int,default=30)
    parser.add_argument("--test-days",type=int,default=30)
    parser.add_argument("--output",type=Path,default=Path("./reports"))
    parser.add_argument("--equity",type=__import__("decimal").Decimal,default=__import__("decimal").Decimal("10000"))
    args=parser.parse_args()
    try:
        dataset=load_archive(args.archive)
        report=run_walk_forward(dataset,training_days=args.training_days,test_days=args.test_days,
                                config=BacktestConfig(starting_equity_usdt=args.equity))
        report["generated_at"]=datetime.now(timezone.utc).isoformat()
        report["dataset_archive"]=str(args.archive.name)
        report["dataset_archive_sha256"]=hashlib.sha256(args.archive.read_bytes()).hexdigest()
        payload=json.dumps(report,indent=2,sort_keys=True,allow_nan=False).encode()
        args.output.mkdir(parents=True,exist_ok=True)
        path=args.output/f"oos-{dataset.exchange.lower()}-{dataset.market.symbol.lower()}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
        path.write_bytes(payload)
        print(json.dumps({"report":str(path),"dataset_sha256":report["dataset_archive_sha256"],
                          "oos_folds":len(report["folds"]),
                          "trades":report["combined_oos_metrics"]["trades"],
                          "return_pct":report["combined_oos_metrics"]["return_pct"],
                          "max_drawdown_pct":report["combined_oos_metrics"]["max_drawdown_pct"]},indent=2))
        return 0
    except Exception as exc:
        print(f"OOS_EVALUATION_FAILED: {type(exc).__name__}: {exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
