"""Dated valuations. Both interactive reads and backfills use the same vendor schema."""

from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from domain.market import as_date, finite_number, stock_code
from providers import get_provider
from providers.akshare_source import _FIELDS, SOURCE
from providers.akshare_source import parse_valuations as parse_valuations
from shared.database import new_session

logger = logging.getLogger(__name__)
TRUSTED_SOURCES = (SOURCE, "tushare_daily_basic")
_COLUMNS = ["symbol", "trade_date", *_FIELDS, "turnover_rate", "volume_ratio", "source"]
_UPSERT = text(
    f"INSERT INTO stock_valuation_daily ({', '.join(_COLUMNS)}) "
    f"VALUES ({', '.join(':' + c for c in _COLUMNS)}) ON DUPLICATE KEY UPDATE "
    + ", ".join(f"{c} = VALUES({c})" for c in [*_FIELDS, "turnover_rate", "volume_ratio", "source"])
)


def _today() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def fetch_valuations(symbol: str) -> list[dict]:
    return get_provider().valuations(stock_code(symbol))


def save_valuations(records: list[dict]) -> None:
    if not records:
        return
    with new_session() as session, session.begin():
        write_valuations(session, records)


def write_valuations(session, records):
    if records:
        session.execute(_UPSERT, records)


def get_valuation(symbol: str, as_of: str | date | None = None) -> dict:
    code = stock_code(symbol)
    cutoff = _today() if as_of is None else as_date(as_of)
    # Old spot rows used the request date and dynamic PE. Legacy LG backfills
    # accepted unlabelled PE and different market-cap units. Require a verified source.
    with new_session() as session:
        row = (
            session.execute(
                text("""
            SELECT * FROM stock_valuation_daily
            WHERE symbol = :code AND trade_date <= :cutoff AND source IN (:source, :other)
            ORDER BY trade_date DESC LIMIT 1
        """),
                {"code": code, "cutoff": cutoff, "source": SOURCE, "other": TRUSTED_SOURCES[1]},
            )
            .mappings()
            .first()
        )
    cached = {}
    if row:
        day = as_date(row["trade_date"])
        cached = {
            "symbol": code,
            "trade_date": day.isoformat(),
            "source": row["source"],
            **{key: finite_number(row.get(key)) for key in (*_FIELDS, "turnover_rate", "volume_ratio")},
        }
        if (cutoff - day).days <= 3:
            return cached
    if as_of is not None:
        return cached
    try:
        records = fetch_valuations(code)
    except Exception as exc:
        logger.warning("估值拉取失败 %s: %s", code, exc)
        return cached
    if not records or (cached and records[-1]["trade_date"] <= cached["trade_date"]):
        return cached
    latest = records[-1]
    try:
        save_valuations([latest])
    except Exception as exc:
        logger.warning("估值缓存写入失败 %s: %s", code, exc)
    return latest
