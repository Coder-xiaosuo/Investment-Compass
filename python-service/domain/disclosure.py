"""Report period rules, isolated from vendor clients and database access."""
from datetime import date
from typing import Any


def parse_report_type(report_date: str) -> str:
    """根据报告日期字符串（如 20260331）推断 report_type。"""
    if report_date.endswith("0331"):
        return "Q1"
    if report_date.endswith("0630"):
        return "Q2"
    if report_date.endswith("0930"):
        return "Q3"
    if report_date.endswith("1231"):
        return "Q4"
    return "Q4"


def report_available_on(report_type: str, report_date: Any) -> date:
    """用统一截止日估算可用日期。无法表示单家公司的真实披露日和更正日。

    规则（A股监管披露截止日）：
        Q1 → 当年 04-30
        Q2 → 当年 08-31
        Q3 → 当年 10-31
        Q4（年报）→ 次年 04-30（如 report_date=2024-12-31 → 2025-04-30）

    report_date 支持 datetime.date 或 "YYYY-MM-DD" 字符串。
    若 report_type 无法识别，则根据 report_date 的月份推断
    （3→Q1、6→Q2、9→Q3、12→Q4），推断不出则返回 report_date 本身。
    """
    if isinstance(report_date, str):
        try:
            d = date.fromisoformat(report_date)
        except ValueError:
            # 非标准日期格式，无法推断，原样返回
            return report_date
    elif isinstance(report_date, date):
        d = report_date
    else:
        return report_date

    rt = (report_type or "").upper()
    if rt == "Q1":
        return date(d.year, 4, 30)
    if rt == "Q2":
        return date(d.year, 8, 31)
    if rt == "Q3":
        return date(d.year, 10, 31)
    if rt == "Q4":
        return date(d.year + 1, 4, 30)

    # report_type 无法识别时按月份推断季度（report_date 通常为季度末）
    month = d.month
    if month == 3:
        return date(d.year, 4, 30)
    if month == 6:
        return date(d.year, 8, 31)
    if month == 9:
        return date(d.year, 10, 31)
    if month == 12:
        return date(d.year + 1, 4, 30)
    return d
