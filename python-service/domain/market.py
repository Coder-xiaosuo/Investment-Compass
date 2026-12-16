"""Shared stock identifiers and numeric units for financial adapters."""
import math
import re
from datetime import date, datetime


def stock_code(value: str) -> str:
    match = re.fullmatch(r"([0-9]{6})(?:\.(SH|SZ|BJ))?", value.strip().upper())
    if not match:
        raise ValueError("请输入六位股票代码")
    code, exchange = match.groups()
    if exchange and exchange != stock_exchange(code):
        raise ValueError("股票代码与交易所不匹配")
    return code


def stock_exchange(code: str) -> str:
    if code[0] in "489":
        return "BJ"
    return "SH" if code[0] in "56" else "SZ"


def as_date(value: str | date) -> date:
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else date.fromisoformat(value)


def finite_number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None
