"""Read-only stock audit, with optional idempotent issue tracking for the maintenance CLI."""

from datetime import timedelta

from sqlalchemy import text

from domain.market import as_date, stock_code, stock_exchange
from providers.common import local_now
from services import trading_calendar_service
from services.valuation_service import TRUSTED_SOURCES
from shared.database import new_session

PREFIX = "[research] "


def inspect_stock(session, symbol):
    code = stock_code(symbol)
    today = local_now().date()

    def query(sql):
        return (
            session.execute(text(sql), {"code": code, "qualified": f"{code}.{stock_exchange(code)}"})
            .mappings()
            .all()
        )

    bars = query("""SELECT trade_date,open,high,low,close,volume,amount FROM market_data
        WHERE symbol IN (:code,:qualified) AND timeframe='1d' AND closed=1 ORDER BY trade_date""")
    quotes = query("""SELECT trade_date,source,close_price,pe_ttm,pb,market_cap
                       FROM stock_valuation_daily WHERE symbol=:code ORDER BY trade_date""")
    reports = query(
        "SELECT report_date, roe, revenue, net_profit FROM stock_financial WHERE symbol=:code ORDER BY report_date DESC"
    )
    versions = query("""SELECT report_date,published_at,revised_at,available_at,observed_at
                        FROM stock_financial_version WHERE symbol=:code""")
    issues = []

    def add(kind, message, day=None, severity="HIGH"):
        issues.append(
            dict(
                issue_type=kind,
                description=PREFIX + message,
                trade_date=str(day) if day else None,
                severity=severity,
            )
        )

    if not query(
        "SELECT 1 FROM stock_metadata WHERE symbol=:code AND stock_name<>'' AND stock_name<>symbol"
    ):
        add("MISSING_SYMBOL", "缺少股票名称或证券代码登记")
    if not bars:
        add("NO_DAILY", "没有已收盘日线")
    valid = {}
    for row in quotes:
        d = as_date(row["trade_date"])
        if row["source"] not in TRUSTED_SOURCES:
            add("LEGACY_VALUATION", "旧估值口径未核实，已排除", d, "LOW")
            continue
        if d > today or any(row[k] is not None and row[k] <= 0 for k in ("close_price", "market_cap")):
            add("INVALID_VALUATION", "估值日期或价格、市值异常", d)
        if row["pe_ttm"] is None and row["pb"] is None:
            add("NO_MULTIPLE", "PE 和 PB 同时缺失", d, "MEDIUM")
        valid[d] = row
    if not valid:
        add("NO_VALUATION", "没有可信来源的历史估值")
    dates = set()
    for row in bars:
        d = as_date(row["trade_date"])
        if d in dates:
            add("DUPLICATE_DATE", "交易日重复", d)
        dates.add(d)
        if (
            d > today
            or not (
                0
                < row["low"]
                <= min(row["open"], row["close"])
                <= max(row["open"], row["close"])
                <= row["high"]
            )
            or row["volume"] < 0
            or row["amount"] < 0
        ):
            add("INVALID_DAILY", "日线价格区间、日期或成交数据异常", d)
        if row["volume"] == 0:
            add("ZERO_VOLUME", "成交量为零，需核对停牌", d, "MEDIUM")
        if d not in valid:
            add("GAP_VALUATION", "日线缺少对应估值", d, "MEDIUM")
    if dates:
        first = min(dates)
        try:
            calendar = trading_calendar_service.load(allow_refresh=False)
        except (FileNotFoundError, RuntimeError):
            add("MISSING_CALENDAR", "本地交易日历不可用，未核对交易日缺口")
        else:
            end = today - timedelta(days=1)
            if calendar[-1] < end or calendar[0] > first:
                add("SHORT_CALENDAR", "交易日历未覆盖全部审计区间", severity="MEDIUM")
            for d in calendar:
                if first <= d <= end and d not in dates and d not in valid:
                    add("GAP_DATE", "交易日缺少日线及估值，需核对停牌", d, "MEDIUM")
        for d in sorted(valid.keys() - dates):
            if d >= first:
                add("GAP_DATE", "有日估值但缺少已收盘日线，需核对停牌", d, "MEDIUM")
    if not reports:
        add("NO_FINANCIAL", "缺少财报")
    periods = {str(v["report_date"]) for v in versions}
    for row in reports:
        d = row["report_date"]
        if str(d) not in periods:
            add("NO_VERSION", "财报缺少可回放版本", d)
        if row["roe"] is None or row["revenue"] is None or row["net_profit"] is None:
            add("REPORT_INCOMPLETE", "财报缺少 ROE、营收或归母净利润", d, "MEDIUM")
    for row in versions:
        if (row["published_at"] and str(row["published_at"])[:10] < str(row["report_date"])) or any(
            row[k] and str(row["available_at"]) < str(row[k]) for k in ("published_at", "revised_at")
        ):
            add("INVALID_VERSION", "版本时点先于报告期、公告或修订", row["report_date"])
    return {
        "symbol": code,
        "periods": sorted(periods, reverse=True),
        "counts": {
            "daily": len(bars),
            "verified_valuations": len(valid),
            "reports": len(reports),
            "versions": len(versions),
        },
        "issues": issues,
    }


def scan(symbol, *, persist=False):
    code = stock_code(symbol)
    with new_session() as session, session.begin():
        if persist:
            session.execute(
                text("SELECT id FROM stock_metadata WHERE symbol=:code FOR UPDATE"), {"code": code}
            )
        report = inspect_stock(session, code)
        if persist:
            rows = session.execute(
                text("""
                SELECT id,issue_type,trade_date FROM data_quality_issue
                WHERE symbol=:code AND status='OPEN' AND description LIKE :prefix FOR UPDATE
            """),
                {"code": code, "prefix": PREFIX + "%"},
            ).mappings()
            open_issues = {(r["issue_type"], str(r["trade_date"])): r["id"] for r in rows}
            found = {(r["issue_type"], str(r["trade_date"])): r for r in report["issues"]}
            for key, row in found.items():
                if key not in open_issues:
                    session.execute(
                        text("""INSERT INTO data_quality_issue
                      (symbol,issue_type,trade_date,severity,description)
                      VALUES (:code,:issue_type,:trade_date,:severity,:description)"""),
                        dict(row, code=code),
                    )
            for key, id_ in open_issues.items():
                if key not in found:
                    session.execute(
                        text("""UPDATE data_quality_issue SET status='FIXED',
                        fix_time=NOW(),fix_by='research-rescan' WHERE id=:id"""),
                        {"id": id_},
                    )
        return report
