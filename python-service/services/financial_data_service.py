"""Financial data service — 财务指标获取与管理。"""

from __future__ import annotations

import logging
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from domain.disclosure import report_available_on as report_available_on
from domain.market import as_date, stock_code
from providers import get_provider
from providers.akshare_source import _parse_financial_df as _parse_financial_df
from providers.common import local_now
from services import report_versions
from shared.database import new_session

logger = logging.getLogger(__name__)


def _insert_or_update(session: Session, record: dict[str, Any]) -> None:
    """插入或更新一条财务数据记录（使用 INSERT … ON DUPLICATE KEY UPDATE）。"""
    columns = [
        "symbol",
        "report_date",
        "report_type",
        "roe",
        "roa",
        "gross_margin",
        "net_margin",
        "operating_margin",
        "revenue",
        "net_profit",
        "total_assets",
        "total_equity",
        "cash_flow_op",
        "revenue_growth",
        "profit_growth",
        "debt_ratio",
        "current_ratio",
        "quick_ratio",
        "eps",
        "bvps",
        "cfps",
        "cash_ratio",
        "cost_ratio",
        "raw_data",
        "source",
    ]
    placeholders = ", ".join(f":{c}" for c in columns)
    # UPDATE 部分（排除主键和唯一键）
    update_parts = [f"{c} = VALUES({c})" for c in columns if c not in ("symbol", "report_date")]
    update_sql = ", ".join(update_parts)

    sql = f"""
        INSERT INTO stock_financial ({", ".join(columns)})
        VALUES ({placeholders})
        ON DUPLICATE KEY UPDATE {update_sql}
    """
    params = {c: record.get(c) for c in columns}
    if params.get("source") is None:
        params["source"] = "akshare"
    session.execute(text(sql), params)


def _row_to_abstract(row) -> dict[str, Any]:
    """将 stock_financial 表的一行转换为清理后的财务摘要 dict。

    处理 Decimal → float，剔除 raw_data / id / created_at / updated_at。
    """
    result = dict(row._mapping)
    if result.get("report_date"):
        result["report_date"] = str(result["report_date"])
    cleaned: dict[str, Any] = {}
    for k, v in result.items():
        if k == "raw_data":
            continue
        if k in ("id", "created_at", "updated_at"):
            continue
        if hasattr(v, "real"):  # Decimal
            cleaned[k] = float(v) if v is not None else None
        else:
            cleaned[k] = v
    return cleaned


def _report_fresh(report_date: Any, max_age_days: int = 130) -> bool:
    """财务摘要是否新鲜：report_date 距今 <= max_age_days 自然日（约一个报告期）。

    财务数据按季度披露，缓存新鲜度窗口比行情（3 天）宽得多，避免频繁触发
    akshare 实时拉取（接口限流风险）。
    """
    try:
        if report_date is None:
            return False
        rd = report_date if isinstance(report_date, date) else date.fromisoformat(str(report_date))
        return 0 <= (local_now().date() - rd).days <= max_age_days
    except Exception:
        return False


def save_reports(session, code, records):
    """Archive old rows before updating the current projection, in the same transaction."""
    if not records:
        raise ValueError("未取得有效财报")
    report_versions.preserve_legacy(session, code)
    report_versions.append(session, records)
    # Use the full Sina summary in the live cache. Never merge additional
    # undated fields into the dated historical payload.
    current = {}
    for rec in records:
        if rec["symbol"] != code:
            raise ValueError("财报代码不匹配")
        current[rec["report_date"]] = rec
    for row in current.values():
        _insert_or_update(session, row)


def get_financial_report(symbol: str, as_of=None, *, strict=False) -> dict[str, Any]:
    code = stock_code(symbol)
    if as_of is not None or strict:
        cutoff = datetime.combine(as_date(as_of), time(15)) if as_of is not None else local_now()
        with new_session() as session:
            reports = report_versions.read(session, code, cutoff, strict=strict)
            return {"symbol": code, "reports": reports}
    with new_session() as session:
        rows = session.execute(
            text("""
            SELECT * FROM stock_financial WHERE symbol = :sym AND report_date <= :day
            ORDER BY report_date DESC LIMIT 4
        """),
            {"sym": code, "day": local_now().date()},
        ).fetchall()
    if not rows or not _report_fresh(rows[0].report_date):
        try:
            records = get_provider().reports(code)
            with new_session() as session, session.begin():
                save_reports(session, code, records)
                rows = session.execute(
                    text("""
                    SELECT * FROM stock_financial WHERE symbol=:code ORDER BY report_date DESC LIMIT 4
                """),
                    {"code": code},
                ).fetchall()
        except Exception:
            logger.exception("财报刷新失败 %s", code)
            if not rows:
                return {"symbol": code, "reports": [], "error": "财报暂不可用"}
    return {"symbol": code, "reports": [_row_to_abstract(row) for row in rows]}


def get_financial_abstract(symbol: str, as_of=None, *, strict=False) -> dict[str, Any]:
    result = get_financial_report(symbol, as_of, strict=strict)
    if result["reports"]:
        return result["reports"][0]
    return {"symbol": result["symbol"], "error": result.get("error") or "无可用时点财报"}
