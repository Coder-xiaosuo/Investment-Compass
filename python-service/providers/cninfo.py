"""Original first-quarter filings. Only ingest unambiguous consolidated tables in CNY."""

import hashlib
import io
import re
from datetime import date
from urllib.parse import parse_qs, urlparse

import httpx
from pypdf import PdfReader

from domain.market import stock_code
from providers.common import day
from shared.akshare_throttle import throttle


def extract_q1(pdf: bytes, code: str, period: date, publication: date, url: str):
    pages = [page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages]
    cover = re.sub(r"\s+", "", "".join(pages[:2]))
    if not all(
        condition in cover
        for condition in (
            f"证券代码：{code}",
            f"{period.year}年第一季度报告",
            "单位：元",
            "本报告期上年同期",
        )
    ):
        raise ValueError("证券代码、报告期、币种或表头无法核实")
    statements = "\n".join(pages)
    if "合并利润表" not in statements:
        raise ValueError("未识别合并利润表")

    def pair(content, label):
        num = r"(-?[0-9][0-9,]*[.][0-9]+)"
        matches = re.findall(label + r"\s*" + num + r"\s+" + num, content)
        if len(matches) != 1:
            raise ValueError(f"字段不唯一或缺失 {label}")
        return [float(x.replace(",", "")) for x in matches[0]]

    summary = re.sub(r"\n(?=[\u4e00-\u9fff])", "", "\n".join(pages[:2]))
    revenue, prior_revenue = pair(statements.split("合并利润表", 1)[1], "一、营业总收入")
    profit, prior_profit = pair(summary, "归属于上市公司股东的净利润")
    cash, _ = pair(summary, "经营活动产生的现金流量净额")
    roe, _ = pair(summary, r"加权平均净资产收益率（%）")
    eps, _ = pair(summary, r"基本每股收益（元/股）")
    return dict(
        symbol=code,
        report_date=period.isoformat(),
        report_type="Q1",
        source="cninfo_original",
        published_at=publication,
        revised_at=publication,
        document_url=url,
        document_sha256=hashlib.sha256(pdf).hexdigest(),
        revenue=revenue,
        net_profit=profit,
        cash_flow_op=cash,
        roe=roe,
        eps=eps,
        revenue_growth=(revenue / prior_revenue - 1) * 100 if prior_revenue > 0 else None,
        profit_growth=(profit / prior_profit - 1) * 100 if prior_profit > 0 else None,
        cash_ratio=cash / profit if profit > 0 else None,
    )


def first_quarter(symbol: str, year: int):
    import akshare as ak

    code = stock_code(symbol)
    throttle()
    notices = ak.stock_zh_a_disclosure_report_cninfo(
        symbol=code, keyword="季度报告", start_date=f"{year}0401", end_date=f"{year}0630"
    )
    candidates = []
    for row in notices.to_dict("records"):
        title = re.sub(r"<[^>]+>|\s+", "", row["公告标题"])
        if (
            str(row["代码"]) == code
            and title.endswith(f"{year}年第一季度报告")
            and not any(x in title for x in ("修订", "更正", "补充", "摘要"))
        ):
            candidates.append(row)
    if len(candidates) != 1:
        raise ValueError("未找到唯一原始季报")
    notice = candidates[0]
    published = day(notice["公告时间"])
    doc_id = parse_qs(urlparse(notice["公告链接"]).query)["announcementId"][0]
    if not doc_id.isdigit() or not published or published <= date(year, 3, 31):
        raise ValueError("公告标识或发布日期异常")
    url = f"https://static.cninfo.com.cn/finalpage/{published}/{doc_id}.PDF"
    response = httpx.get(url, timeout=25)
    response.raise_for_status()
    return extract_q1(response.content, code, date(year, 3, 31), published, url)
