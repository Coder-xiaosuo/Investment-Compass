"""Backfill verified daily valuations using the same mapping as the research API."""
import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.valuation_service import fetch_valuations, save_valuations


def main() -> int:
    parser = argparse.ArgumentParser(description="按交易日回填东方财富估值")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--dry-run", action="store_true", help="只读取并显示数据范围")
    args = parser.parse_args()
    try:
        rows = fetch_valuations(args.symbol)
        if not rows:
            logging.error("无有效估值数据")
            return 1
        print(args.symbol, len(rows), rows[0]["trade_date"], rows[-1]["trade_date"])
        if args.dry_run:
            print(rows[-1])
        else:
            save_valuations(rows)
    except Exception as exc:
        logging.error("估值回填失败 %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
