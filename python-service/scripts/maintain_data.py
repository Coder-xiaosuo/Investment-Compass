"""Audit one security, with explicit opt-in for persisted scans or real vendor backfill."""

import argparse
import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from domain.market import stock_code
from providers import get_provider
from providers.common import local_now
from services.data_quality import scan
from services.financial_data_service import save_reports
from services.kline_cache_service import bump_kline_version
from services.market_data_service import bars_to_rows, write_bars
from services.valuation_service import write_valuations
from shared.database import new_session


def summary(code, persist):
    result = scan(code, persist=persist)
    print(
        json.dumps(
            {
                "symbol": code,
                **result["counts"],
                "issues": dict(Counter(i["issue_type"] for i in result["issues"])),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description="默认只读审计单只股票")
    parser.add_argument("--symbol", type=stock_code, required=True)
    parser.add_argument(
        "--start", type=date.fromisoformat, default=local_now().date() - timedelta(days=1095)
    )
    parser.add_argument("--persist", action="store_true", help="更新问题台账")
    parser.add_argument("--backfill", action="store_true", help="回填财报、估值与行情，并记录审计结果")
    parser.add_argument("--provider", choices=["akshare", "tushare"])
    parser.add_argument("--original-q1", type=int, help="仅从巨潮原始一季报补录一个版本，参数为年份")
    args = parser.parse_args()
    code = args.symbol
    end = local_now().date() - timedelta(days=1)
    if args.backfill and args.original_q1 is not None:
        parser.error("原文补录与行情回填需分开执行")
    if args.backfill and args.start > end:
        parser.error("起始日期不能晚于昨日")
    summary(code, args.persist or args.backfill)
    if args.original_q1:
        from providers.cninfo import first_quarter
        from services.report_versions import append

        record = first_quarter(code, args.original_q1)
        with new_session() as session, session.begin():
            append(session, [record])
        print(record["report_date"], record["document_url"], record["document_sha256"])
        summary(code, True)
        return
    if not args.backfill:
        return
    provider = get_provider(args.provider)
    records = provider.reports(code)
    values = [
        r for r in provider.valuations(code) if args.start <= date.fromisoformat(r["trade_date"]) <= end
    ]
    bars = provider.daily(code, args.start, end)
    rows = bars_to_rows(code, bars)
    if not records or not values or not rows or len(rows) != len(bars):
        raise RuntimeError(
            f"供应商未返回完整数据，取消写入 reports={len(records)} valuation={len(values)} daily={len(rows)}/{len(bars)}"
        )
    name = next((r.get("name") for r in records if r.get("name")), None)
    with new_session() as session, session.begin():
        if name:
            session.execute(
                text("""INSERT INTO stock_metadata(symbol,stock_name,type,source)
                VALUES(:code,:name,'STOCK',:source) ON DUPLICATE KEY UPDATE
                stock_name=IF(stock_name='' OR stock_name=symbol,VALUES(stock_name),stock_name)"""),
                {"code": code, "name": name, "source": provider.name},
            )
        save_reports(session, code, records)
        write_valuations(session, values)
        write_bars(session, rows)
    bump_kline_version(code)
    summary(code, True)


if __name__ == "__main__":
    main()
