"""Java owns watchlist membership, grouping, quotes and ordering."""
import os
import re
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError


class WatchlistError(Exception):
    pass


class WatchlistItem(BaseModel):
    symbol: str
    symbolName: str = ""
    groupName: str
    close: float | None = None
    changePct: float | None = None
    tradeDate: str | None = None


def _request(method: str, path: str, **kwargs) -> Any:
    base = os.getenv("JAVA_API_BASE_URL", "http://127.0.0.1:8879/api").rstrip("/")
    try:
        response = httpx.request(method, base + path, timeout=8, trust_env=False, **kwargs)
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise WatchlistError("自选股服务不可用，操作结果未确认，请稍后查询列表") from exc
    if not isinstance(body, dict) or body.get("code") != 0:
        reason = body.get("message") if isinstance(body, dict) else None
        raise WatchlistError(reason or "自选股服务返回异常")
    return body.get("data")


def _symbol(identifier: str) -> str:
    value = identifier.strip()
    if re.fullmatch(r"[0-9]{6}(?:\.(?:SH|SZ|BJ))?", value, re.I):
        return value
    if value:
        rows = _request("GET", "/stock/search", params={"keyword": value, "limit": 20})
        symbols = {r["symbol"] for r in rows if isinstance(r, dict) and r.get("stockName") == value
                   and r.get("symbol")} if isinstance(rows, list) else set()
        if len(symbols) == 1:
            return symbols.pop()
    raise WatchlistError("无法唯一确定股票，请提供六位股票代码")


def add_to_watchlist(identifier: str, group_name: str | None = None) -> WatchlistItem:
    data = _request("POST", "/watchlist/add", json={"symbol": _symbol(identifier), "groupName": group_name})
    try:
        return WatchlistItem.model_validate(data)
    except ValidationError as exc:
        raise WatchlistError("添加结果未确认，请查询自选股列表") from exc


def remove_from_watchlist(identifier: str, group_name: str | None = None) -> bool:
    data = _request("POST", "/watchlist/remove", json={"symbol": _symbol(identifier), "groupName": group_name})
    if not isinstance(data, bool):
        raise WatchlistError("移除结果未确认，请查询自选股列表")
    return data


def get_watchlist() -> list[WatchlistItem]:
    rows = _request("GET", "/watchlist/list")
    if not isinstance(rows, list):
        raise WatchlistError("自选股列表响应异常")
    try:
        return [WatchlistItem.model_validate(row) for row in rows]
    except ValidationError as exc:
        raise WatchlistError("自选股列表响应异常") from exc
