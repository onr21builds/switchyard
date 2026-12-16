"""Compare scripted refund scenarios in temporary local ledgers."""

import argparse
from pathlib import Path

from .runner import ROOT, run_all, run_gaps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=ROOT / "runs", help="directory for local reports"
    )
    parser.add_argument(
        "--save-regressions", action="store_true", help="save replay cases under OUT/regressions"
    )
    args = parser.parse_args()
    run_all(args.out, args.out / "regressions" if args.save_regressions else None)
    run_gaps(args.out)
    for report in ("summary.md", "gaps.md"):
        print((args.out / report).read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
