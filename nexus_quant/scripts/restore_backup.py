from __future__ import annotations
import argparse,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.ops.backup import restore_archive

def main():
    parser=argparse.ArgumentParser(description="Restore a NEXUS backup into a new, empty directory.")
    parser.add_argument("archive",type=Path)
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    print(restore_archive(args.archive,args.destination))
    return 0
if __name__=="__main__": raise SystemExit(main())
