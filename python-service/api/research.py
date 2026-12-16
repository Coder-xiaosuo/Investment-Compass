from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from api.responses import BaseResponse
from services import news_service as news_svc

logger = logging.getLogger(__name__)
router = APIRouter()


class NewsSyncRequest(BaseModel):
    """手动同步请求：指定要同步个股新闻的股票列表（可为空）。"""
    symbols: list[str] = []


@router.get("/api/news/list")
def news_list(
    symbol: Optional[str] = Query(None, description="股票代码过滤，如 600519；不填=返回全市场资讯+快讯"),
    source: Optional[str] = Query(None, description="em_news / cls_telegraph / em_global；不填=全部"),
    days: int = Query(7, ge=1, le=365, description="只查最近 N 天"),
    limit: int = Query(100, ge=1, le=500, description="返回条数上限"),
):
    """查询新闻/快讯列表。

    DB 数据不足时自动触发 AkShare 实时拉取并入库后再返回。
    """
    try:
        rows = news_svc.list_news(symbol=symbol, source=source, days=days, limit=limit)
        return BaseResponse(data={"total": len(rows), "items": rows})
    except Exception as exc:
        logger.error("news_list failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.get("/api/research/list")
def research_list(
    symbol: Optional[str] = Query(None, description="股票代码过滤"),
    institute: Optional[str] = Query(None, description="机构名过滤，模糊匹配，如 '国信' / '中信'"),
    rating: Optional[str] = Query(None, description="买入 / 增持 / 中性 / 减持 / 卖出"),
    days: int = Query(90, ge=1, le=730, description="只查最近 N 天"),
    limit: int = Query(200, ge=1, le=1000, description="返回条数上限"),
):
    """查询券商研报列表。

    DB 数据不足时自动触发 AkShare 实时拉取并入库后再返回。
    """
    try:
        rows = news_svc.list_research_reports(
            symbol=symbol, institute=institute, rating=rating, days=days, limit=limit,
        )
        return BaseResponse(data={"total": len(rows), "items": rows})
    except Exception as exc:
        logger.error("research_list failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.post("/api/news/sync")
def news_sync(req: NewsSyncRequest = NewsSyncRequest()):
    """手动同步所有资讯来源：财联社电报 + 东方财富全球资讯 + 券商研报 + 指定股票的个股新闻。

    推荐调用方式（Java cron / 手动触发）：
        POST /api/news/sync  {"symbols": ["600519", "000001"]}
    """
    try:
        stats = news_svc.sync_all_news(symbols=req.symbols if req else [])
        total = sum(stats.values())
        return BaseResponse(
            data=stats,
            message=f"同步完成: total={total} 条",
        )
    except Exception as exc:
        logger.error("news_sync failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)
