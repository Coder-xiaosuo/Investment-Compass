"""
股票工具函数 — 股票标识解析。

替代旧的 ``agents/investment_analysis.py`` 中的对应函数，供新路径使用。
无业务逻辑依赖，纯工具函数。
"""

from __future__ import annotations

import logging
import re
from typing import Optional



logger = logging.getLogger(__name__)

# ── 常见股票名称 → 代码映射（兜底） ────────────────────────────────────────────

_STOCK_NAME_MAP: dict[str, str] = {
    "贵州茅台": "600519",
    "茅台": "600519",
    "五粮液": "000858",
    "宁德时代": "300750",
    "比亚迪": "002594",
    "招商银行": "600036",
    "平安银行": "000001",
    "中信证券": "600030",
}

# ── 股票代码正则（匹配独立 6 位数字，避免误匹配日期/数量） ───────────────────

_STOCK_CODE_RE = re.compile(r"(?<!\d)\d{6}(?!\d)")

def resolve_symbol(identifier: str) -> Optional[str]:
    """解析股票标识。

    - 6 位数字代码 → 查 DB 补全交易所后缀（600519 → 600519.SH）
    - 名称 → 查映射表 + 兜底 DB
    - 其他 → 直接返回

    Args:
        identifier: 股票代码（6位数字）或名称。

    Returns:
        解析后的 symbol，失败返回 None。
    """
    identifier = (identifier or "").strip()
    if not identifier:
        return None

    if identifier.isdigit() and len(identifier) == 6:
        # 查 DB 补全交易所后缀
        try:
            from services.stock_metadata_service import search_stocks

            matches = search_stocks(identifier, limit=1)
            if matches:
                return matches[0].get("symbol")
        except Exception:
            pass
        return identifier

    # 简单名称映射
    if identifier in _STOCK_NAME_MAP:
        return _STOCK_NAME_MAP[identifier]

    # 兜底查 DB
    try:
        from services.stock_metadata_service import search_stocks

        matches = search_stocks(identifier, limit=1)
        if matches:
            return matches[0].get("symbol")
    except Exception:
        pass
    return None


def extract_stock_identifier(text: str) -> str:
    """从自然语言句子中提取股票代码或名称。

    优先级：
      1. 正则匹配 6 位数字代码（如 "帮我分析600519" → "600519"）
      2. 名称映射表子串匹配（如 "分析一下贵州茅台" → "贵州茅台"）
      3. DB 模糊匹配（完整句子兜底）
      4. 都无法提取 → 返回原句

    Args:
        text: 用户输入的自然语言句子。

    Returns:
        提取出的股票标识（代码或名称）；无法提取时返回原句。
    """
    text = (text or "").strip()
    if not text:
        return ""

    # 1. 6 位数字代码
    m = _STOCK_CODE_RE.search(text)
    if m:
        return m.group(0)

    # 2. 名称映射表子串匹配（按名称长度降序，优先匹配更长名称）
    for name in sorted(_STOCK_NAME_MAP, key=len, reverse=True):
        if name in text:
            return name

    # 3. DB 模糊匹配
    try:
        from services.stock_metadata_service import search_stocks

        matches = search_stocks(text, limit=1)
        if matches:
            return matches[0].get("symbol") or text
    except Exception:
        pass

    # 4. 兜底返回原句
    return text
