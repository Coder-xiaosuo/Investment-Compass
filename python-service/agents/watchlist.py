"""自选股工具。仅转发用户指定的操作，分组和幂等规则由 Java 统一执行。"""
from typing import Optional

from langchain.tools import tool
from pydantic import BaseModel, Field

from services import watchlist_service as watchlist
from shared.config import get_llm


class WatchlistResult(BaseModel):
    """自选股管理操作的标准化结果 — 子 Agent 返回给主 Agent 的 Schema。

    主 Agent 收到此 JSON 后可编程解析，而非处理自由文本。
    """

    success: bool = Field(description="操作是否成功")
    message: str = Field(description="面向用户的操作结果文本")
    action: str = Field(description="执行的操作类型：add / remove / list")
    stock_identifier: Optional[str] = Field(
        default=None, description="操作的股票标识（add/remove 时）"
    )
    items: Optional[list[dict]] = Field(
        default=None, description="自选股列表（list 操作时返回）"
    )


def _change(action: str, identifier: str, group: str | None) -> str:
    try:
        if action == "add":
            item = watchlist.add_to_watchlist(identifier, group)
            message = f"{item.symbol} 已在自选股「{item.groupName}」中"
        elif watchlist.remove_from_watchlist(identifier, group):
            message = f"已从指定分组移除 {identifier}"
        else:
            raise watchlist.WatchlistError("该分组中没有这只股票")
        success = True
    except watchlist.WatchlistError as exc:
        success, message = False, str(exc)
    return WatchlistResult(success=success, message=message, action=action,
                           stock_identifier=identifier).model_dump_json()


@tool
def add_watchlist(stock_identifier: str, group_name: str | None = None) -> str:
    """将六位股票代码或准确名称加入指定分组，未指定分组时省略 group_name。"""
    return _change("add", stock_identifier, group_name)


@tool
def remove_watchlist(stock_identifier: str, group_name: str | None = None) -> str:
    """按六位股票代码或准确名称从指定分组移除。省略分组只影响默认组。"""
    return _change("remove", stock_identifier, group_name)


@tool
def list_watchlist() -> str:
    """查询各分组自选股及最新收盘行情。"""
    try:
        rows = watchlist.get_watchlist()
    except watchlist.WatchlistError as exc:
        return WatchlistResult(success=False, message=str(exc), action="list").model_dump_json()
    lines = []
    for row in rows:
        price = "—" if row.close is None else f"{row.close:.2f}"
        change = "—" if row.changePct is None else f"{row.changePct:+.2f}%"
        lines.append(f"「{row.groupName}」{row.symbol} {row.symbolName} {price} {change} {row.tradeDate or ''}")
    return WatchlistResult(success=True, message="\n".join(lines) or "暂无自选股", action="list",
                           items=[row.model_dump() for row in rows]).model_dump_json()


SYSTEM_PROMPT = """通过 add_watchlist、remove_watchlist、list_watchlist 管理自选股。
原样传递用户指定的股票和分组，未指定分组时省略 group_name。名称不明确时请用户提供代码。
严格按工具结果用中文返回 WatchlistResult，缺失行情标为暂无，操作未确认时不得声称成功。"""

WATCHLIST_SUBAGENT: dict = {
    "name": "watchlist_manage",
    "description": "管理自选股：添加股票(add)、移除股票(remove)、查询自选股列表(list)",
    # 工具型结构化子 Agent：DeepSeek thinking 模式不支持 tool_choice，
    # 而 create_agent 对 response_format + tools 会强制 tool_choice → 必须关闭 thinking
    "system_prompt": SYSTEM_PROMPT,
    "tools": [add_watchlist, remove_watchlist, list_watchlist],
    "response_format": WatchlistResult,
}


def build_watchlist_agent() -> dict:
    """Bind the current model when building the agent, never during module import."""
    return {**WATCHLIST_SUBAGENT, "model": get_llm(enable_thinking=False)}
