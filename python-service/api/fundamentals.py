from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, Query

from api.responses import BaseResponse
from services.research_data import ResearchData

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/api/financial/abstract")
def financial_abstract(
    symbol: str = Query(..., description="股票代码，如 600519"),
    as_of: date | None = Query(None, description="历史查询日，仅查询截至当天可用的数据"),
    strict: bool = Query(False, description="仅返回在截止日收盘前已被本系统实际采集的财报版本"),
) -> BaseResponse:
    """获取指定股票最新一期结构化财务摘要（ROE/毛利率/营收/利润等）。"""
    try:
        data = ResearchData(symbol, as_of, strict).financials()
        return BaseResponse(data=data)
    except Exception as exc:
        logger.error("financial_abstract failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.get("/api/financial/report")
def financial_report(
    symbol: str = Query(..., description="股票代码，如 600519"),
    as_of: date | None = Query(None, description="历史查询日，仅查询截至当天可用的数据"),
    strict: bool = Query(False, description="仅返回在截止日收盘前已被本系统实际采集的财报版本"),
) -> BaseResponse:
    """获取指定股票最近 4 期完整财务报表。"""
    try:
        data = ResearchData(symbol, as_of, strict).reports()
        return BaseResponse(data=data)
    except Exception as exc:
        logger.error("financial_report failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.get("/api/valuation")
def valuation(
    symbol: str = Query(..., description="股票代码，如 600519"),
    as_of: date | None = Query(None, description="历史查询日，仅查询截至当天可用的数据"),
) -> BaseResponse:
    """获取指定股票最新估值数据（PE/PB/PS/市值等）。"""
    try:
        data = ResearchData(symbol, as_of).valuation()
        return BaseResponse(data=data)
    except Exception as exc:
        logger.error("valuation failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.get("/api/financial/versions")
def versions(symbol: str, report_date: date, as_of: date | None = None, strict: bool = False):
    """按报告期列出可见版本及其公告、更新、采集时间。"""
    try:
        return BaseResponse(data=ResearchData(symbol, as_of, strict).versions(report_date))
    except ValueError as exc:
        return BaseResponse(code=-1, message=str(exc))


@router.get("/api/financial/quality")
def quality(symbol: str):
    """只读核对证券的历史数据，更新台账需要执行维护脚本。"""
    from services.data_quality import scan

    try:
        return BaseResponse(data=scan(symbol))
    except ValueError as exc:
        return BaseResponse(code=-1, message=str(exc))
