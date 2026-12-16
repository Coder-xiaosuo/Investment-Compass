"""AkShare market, valuation and financial data in a common schema."""

from __future__ import annotations

import json
import logging
import re
from datetime import date
from typing import Any

from domain.disclosure import parse_report_type
from domain.market import finite_number, stock_code, stock_exchange
from providers.common import daily_bars, day, local_now
from shared.akshare_throttle import throttle

logger = logging.getLogger(__name__)
SOURCE = "akshare_stock_value_em"
# stock_value_em exposes PE_TTM, PE_LAR, PB_MRQ and PS_TTM separately.
_FIELDS = {
    "close_price": "当日收盘价",
    "pe_ttm": "PE(TTM)",
    "pe_static": "PE(静)",
    "pb": "市净率",
    "ps_ttm": "市销率",
    "market_cap": "总市值",
    "float_market_cap": "流通市值",
}


def parse_valuations(frame, symbol: str) -> list[dict]:
    if frame is None or frame.empty:
        return []
    if "数据日期" not in frame or "PE(TTM)" not in frame:
        raise ValueError("估值数据缺少交易日或 PE(TTM) 列")
    code = stock_code(symbol)
    today = local_now().date()
    records = {}
    for row in frame.to_dict("records"):
        try:
            day = date.fromisoformat(str(row["数据日期"])[:10])
        except ValueError:
            continue
        values = {key: finite_number(row.get(label)) for key, label in _FIELDS.items()}
        if day > today or all(value is None for value in values.values()):
            continue
        records[day] = {
            "symbol": code,
            "trade_date": day.isoformat(),
            "source": SOURCE,
            **values,
            "turnover_rate": None,
            "volume_ratio": None,
        }
    return [records[day] for day in sorted(records)]


# akshare stock_financial_abstract 指标名称 → DB 列名映射
_INDICATOR_MAP: dict[str, str] = {
    "净资产收益率(ROE)": "roe",
    "总资产报酬率(ROA)": "roa",
    "毛利率": "gross_margin",
    "销售净利率": "net_margin",
    "营业利润率": "operating_margin",
    "营业总收入": "revenue",
    "总资产": "total_assets",
    "归母净利润": "net_profit",
    "经营现金流量净额": "cash_flow_op",
    "营业总收入增长率": "revenue_growth",
    "归属母公司净利润增长率": "profit_growth",
    "资产负债率": "debt_ratio",
    "流动比率": "current_ratio",
    "速动比率": "quick_ratio",
    "基本每股收益": "eps",
    "每股净资产": "bvps",
    "每股现金流": "cfps",
    "经营活动净现金/归属母公司的净利润": "cash_ratio",
    "股东权益合计(净资产)": "total_equity",
    "期间费用率": "cost_ratio",
}


def _parse_financial_df(df: Any, symbol: str) -> list[dict[str, Any]]:
    """解析 akshare.stock_financial_abstract 返回的 DataFrame，生成入库记录。"""

    # 确认必要列存在
    if "指标" not in df.columns:
        logger.error("缺少「指标」列，无法解析财务数据: %s", df.columns.tolist())
        return []

    # Ignore invalid fiscal periods. Duplicate rows can occur under different sections.
    indicators = [str(v).strip() for v in df["指标"]]
    periods = {}
    for idx, label in enumerate(df.columns):
        key = str(label).strip().replace("-", "")
        if not re.fullmatch(r"[0-9]{4}(0331|0630|0930|1231)", key):
            continue
        day = date.fromisoformat(key)
        if day > date.today():
            continue
        values = periods.setdefault(key, {})
        for indicator, raw in zip(indicators, df.iloc[:, idx]):
            numeric = finite_number(raw)
            if numeric is not None:
                values.setdefault(indicator, numeric)

    records = []
    for key, values in sorted(periods.items(), reverse=True):
        data = {col: values[name] for name, col in _INDICATOR_MAP.items() if name in values}
        if not data:
            continue
        records.append(
            {
                "symbol": symbol,
                "report_date": date.fromisoformat(key).isoformat(),
                "report_type": parse_report_type(key),
                "raw_data": json.dumps(values, ensure_ascii=False),
                **data,
            }
        )
    return records


_EM_REPORT = {
    "roe": "ROEJQ",
    "gross_margin": "XSMLL",
    "net_margin": "XSJLL",
    "revenue": "TOTALOPERATEREVE",
    "net_profit": "PARENTNETPROFIT",
    "revenue_growth": "TOTALOPERATEREVETZ",
    "profit_growth": "PARENTNETPROFITTZ",
    "debt_ratio": "ZCFZL",
    "current_ratio": "LD",
    "quick_ratio": "SD",
    "eps": "EPSJB",
    "bvps": "BPS",
    "cfps": "MGJYXJJE",
}


def parse_em_reports(frame, code: str) -> list[dict]:
    records = []
    for row in frame.to_dict("records"):
        period = day(row.get("REPORT_DATE"))
        if not period or period > local_now().date() or str(row.get("SECURITY_CODE")) != code:
            continue
        if period.strftime("%m%d") not in ("0331", "0630", "0930", "1231"):
            continue
        if row.get("CURRENCY") not in (None, "CNY", "人民币"):
            raise ValueError("财报币种未经核实")
        values = {field: finite_number(row.get(key)) for field, key in _EM_REPORT.items()}
        if all(v is None for v in values.values()):
            continue
        records.append(
            {
                "symbol": code,
                "report_date": period.isoformat(),
                "report_type": parse_report_type(period.strftime("%Y%m%d")),
                **values,
                "source": "akshare_em_report",
                "published_at": day(row.get("NOTICE_DATE")),
                "revised_at": day(row.get("UPDATE_DATE")),
                "name": row.get("SECURITY_NAME_ABBR"),
                "raw_data": json.dumps({v: values[k] for k, v in _EM_REPORT.items()}, ensure_ascii=False),
            }
        )
    return records


class AkShareProvider:
    name = "akshare"

    def valuations(self, code):
        import akshare as ak

        throttle()
        return parse_valuations(ak.stock_value_em(symbol=code), code)

    def reports(self, code):
        import akshare as ak

        throttle()
        try:
            frame = ak.stock_financial_analysis_indicator_em(
                symbol=f"{code}.{stock_exchange(code)}", indicator="按报告期"
            )
            records = parse_em_reports(frame, code)
        except (ConnectionError, OSError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("东财财报不可用 %s", type(exc).__name__)
            records = []
        # Sina carries additional fields such as operating cash flow. Keep its
        # undated observations separate from the historical, dated EM payload.
        try:
            throttle()
            sina = _parse_financial_df(ak.stock_financial_abstract(symbol=code), code)
        except Exception:
            if records:
                return records
            raise
        return records + [dict(row, source="akshare_sina_report") for row in sina]

    def daily(self, code, start, end, *, route=None):
        import akshare as ak

        params = dict(start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"), adjust="qfq")
        if route not in (None, "eastmoney", "sina"):
            raise ValueError("未知行情通道")
        if route != "sina":
            try:
                throttle()
                df = ak.stock_zh_a_hist(symbol=code, period="daily", **params)
                rows = df.rename(
                    columns={
                        "日期": "date",
                        "开盘": "open",
                        "最高": "high",
                        "最低": "low",
                        "收盘": "close",
                        "成交量": "volume",
                        "成交额": "amount",
                        "涨跌幅": "pct_chg",
                    }
                ).to_dict("records")
                for row in rows:
                    row["volume"] = float(row["volume"]) * 100  # East Money reports lots
                result = daily_bars(rows, start, end)
                if result or route:
                    return result
            except Exception:
                if route:
                    raise
        throttle()
        df = ak.stock_zh_a_daily(symbol=stock_exchange(code).lower() + code, **params)
        return daily_bars(df.to_dict("records"), start, end)
