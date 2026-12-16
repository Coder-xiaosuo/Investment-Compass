from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from services import market_data_service as mds
from services.research_data import ResearchData
from services import stock_metadata_service as sms
from services import sync_service as sync_svc

logger = logging.getLogger(__name__)
router = APIRouter()


class FetchMarketRequest(BaseModel):
    symbols: list[str]


class FetchMarketResponse(BaseModel):
    code: int = 0
    message: str = "success"
    data: Optional[dict[str, Any]] = None


class RealtimeQuote(BaseModel):
    symbol: str
    close: Optional[float] = None
    change_pct: Optional[float] = None
    pre_close: Optional[float] = None
    trade_date: Optional[str] = None


class RealtimeQuoteResponse(BaseModel):
    code: int = 0
    message: str = "success"
    data: list[RealtimeQuote] = []


class KlineBar(BaseModel):
    symbol: str
    trade_date: str
    timeframe: str = "1d"
    ts_open: int
    open: float
    high: float
    low: float
    close: float
    volume: int
    amount: float | None = None
    pct_chg: Optional[float] = None
    closed: int = 1


class KlineHistoryResponse(BaseModel):
    code: int = 0
    message: str = "success"
    data: Optional[dict[str, Any]] = None


class StockSearchItem(BaseModel):
    symbol: str
    stockName: str


class StockSearchResponse(BaseModel):
    code: int = 0
    message: str = "success"
    data: list[StockSearchItem] = []


class InitMetadataResponse(BaseModel):
    code: int = 0
    message: str = "success"
    data: Optional[dict[str, Any]] = None


class BatchFetchRequest(BaseModel):
    symbols: list[str]
    start_year: int
    end_year: int
    concurrency: int = 2


class BatchFetchResult(BaseModel):
    symbol: str
    success: bool
    records_fetched: int = 0
    message: str = ""
    task_id: Optional[int] = None


class BatchFetchResponse(BaseModel):
    code: int = 0
    message: str = "success"
    data: Optional[list[BatchFetchResult]] = None


class SyncTaskStatus(BaseModel):
    id: int
    symbol: str
    start_year: int
    end_year: int
    current_year: int
    status: str
    records_fetched: int
    retry_count: int
    error_msg: Optional[str] = None
    updated_at: Optional[str] = None


class SyncTaskStatusResponse(BaseModel):
    code: int = 0
    message: str = "success"
    data: list[SyncTaskStatus] = []


# ── /api/fetch/market — 增量更新 ───────────────────────────────────────────

@router.post("/api/fetch/market")
def fetch_market(req: FetchMarketRequest) -> FetchMarketResponse:
    """POST 方式触发增量更新（Java/Python SDK 友好）。"""
    total_records, errors = sync_svc.sync_symbols(req.symbols)
    if errors:
        return FetchMarketResponse(
            code=0,
            message=f"部分成功: {len(errors)} 个失败 - {'; '.join(errors)}",
            data={"records_fetched": total_records},
        )
    return FetchMarketResponse(code=0, message="同步完成", data={"records_fetched": total_records})


@router.get("/api/fetch/market")
def fetch_market_get(
    symbols: str = Query(..., description="逗号分隔的股票代码，如 000001,600519"),
) -> FetchMarketResponse:
    """GET 方式触发增量更新（Java cron 触发友好）。

    Java DataSyncJob 可通过以下方式调用：
        curl "http://python:8002/api/fetch/market?symbols=000001,600519"
    """
    sym_list = [s.strip() for s in symbols.split(",") if s.strip()]
    if not sym_list:
        return FetchMarketResponse(code=-1, message="symbols 参数为空", data=None)
    total_records, errors = sync_svc.sync_symbols(sym_list)
    if errors:
        return FetchMarketResponse(
            code=0,
            message=f"部分成功: {len(errors)} 个失败 - {'; '.join(errors)}",
            data={"records_fetched": total_records},
        )
    return FetchMarketResponse(code=0, message="同步完成", data={"records_fetched": total_records})


# ── /api/fetch/batch — 批量历史回填 ──────────────────────────────────────────

@router.post("/api/fetch/batch")
def batch_fetch(req: BatchFetchRequest) -> BatchFetchResponse:
    """批量拉取指定股票的历史日线数据（断点续传 + 并发）。"""
    try:
        results = sync_svc.batch_fetch(req.symbols, req.start_year, req.end_year, req.concurrency)
        success_count = sum(1 for r in results if r["success"])
        total_records = sum(r["records_fetched"] for r in results)
        results_models = [BatchFetchResult(**r) for r in results]
        return BatchFetchResponse(
            code=0,
            message=f"批量同步完成: {success_count}/{len(req.symbols)} 成功, 共 {total_records} 条记录",
            data=results_models,
        )
    except ValueError as exc:
        return BatchFetchResponse(code=-1, message=str(exc), data=None)


# ── /api/fetch/batch/status — 任务状态查询 ───────────────────────────────────

@router.get("/api/fetch/batch/status")
def batch_fetch_status(
    symbols: str = Query(..., description="逗号分隔的股票代码"),
    start_year: int = Query(..., description="起始年份"),
    end_year: int = Query(..., description="结束年份"),
) -> SyncTaskStatusResponse:
    """查询批量回填任务状态（断点续传进度）。"""
    from services import sync_task_service as sts

    sym_list = [s.strip() for s in symbols.split(",") if s.strip()]
    if not sym_list:
        return SyncTaskStatusResponse(data=[])
    tasks = sts.get_task_status_by_symbols(sym_list, start_year, end_year)
    return SyncTaskStatusResponse(data=[SyncTaskStatus(**t) for t in tasks])


# ── /api/fetch/sync — 单只股票按需同步 ──────────────────────────────────────

class SyncSymbolRequest(BaseModel):
    symbol: str


@router.post("/api/fetch/sync")
def sync_symbol(req: SyncSymbolRequest):
    """单只股票按需同步（后台线程执行，不阻塞响应）。

    前端查不到 K 线时调用此接口，后台启动 AkShare 拉取数据到 market_data 表。
    """
    try:
        import threading
        threading.Thread(target=sync_svc.sync_one_symbol, args=(req.symbol,), daemon=True).start()
        return {"code": 0, "message": f"正在同步 {req.symbol} 的数据"}
    except Exception as exc:
        logger.error("sync_symbol failed: %s", exc)
        return {"code": -1, "message": f"同步启动失败: {exc}"}


# ── /api/quote/realtime — 实时行情 ──────────────────────────────────────────

@router.get("/api/quote/realtime")
def realtime_quote(
    symbols: str = Query(..., description="逗号分隔的股票代码"),
) -> RealtimeQuoteResponse:
    """查询最新行情（从 market_data 表读取最新交易日数据）。"""
    sym_list = [s.strip() for s in symbols.split(",") if s.strip()]
    if not sym_list:
        return RealtimeQuoteResponse(data=[])
    quotes_dict = mds.get_realtime_quote(sym_list)
    quotes = [RealtimeQuote(**q) for q in quotes_dict]
    return RealtimeQuoteResponse(data=quotes)


# ── /api/kline/history — 历史 K 线 ───────────────────────────────────────────

@router.get("/api/kline/history")
def kline_history(
    symbol: str = Query(..., description="股票代码，如 000001"),
    timeframe: str = Query("1d", description="K线周期，支持 1d/D/d"),
    start_date: Optional[str] = Query(None, description="开始日期 YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="结束日期 YYYY-MM-DD"),
    limit: int = Query(120, ge=1, le=1000, description="返回条数上限，默认120，最大1000"),
) -> KlineHistoryResponse:
    """查询历史 K 线数据（从 market_data 表读取，按日期升序返回）。"""
    tf = "1d" if timeframe.lower() in ("d", "1d", "daily") else timeframe
    bars = ResearchData(symbol, end_date).history(limit, tf, start_date)
    return KlineHistoryResponse(data={"symbol": symbol, "timeframe": tf, "bars": bars})


# ── /api/stock/search — 股票搜索 ────────────────────────────────────────────

@router.get("/api/stock/search")
def stock_search(
    keyword: str = Query(..., description="搜索关键词（代码或名称）"),
    limit: int = Query(10, description="返回条数上限"),
) -> StockSearchResponse:
    """搜索 A 股股票（代码或名称匹配）。"""
    results = sms.search_stocks(keyword, limit)
    items = [StockSearchItem(**r) for r in results]
    return StockSearchResponse(data=items)


# ── /api/stock/init-metadata — 全量初始化品种列表 ────────────────────────────

@router.post("/api/stock/init-metadata")
def init_metadata() -> InitMetadataResponse:
    """全量同步 A 股品种列表到 stock_metadata 表。"""
    try:
        data = sms.init_metadata()
        if data.get("total_count", 0) == 0:
            return InitMetadataResponse(code=-1, message="AkShare 未返回数据", data=None)
        return InitMetadataResponse(
            code=0,
            message=f"同步完成: {data['success_count']} 成功, {data['failed_count']} 失败",
            data=data,
        )
    except Exception as exc:
        logger.error("init_metadata failed: %s", exc)
        return InitMetadataResponse(code=-1, message=f"同步失败: {exc}", data=None)
