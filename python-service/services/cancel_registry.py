"""会话级软取消标记（协作式取消）。

背景：用户在有流进行时发送新消息，若前端直接 abort（AbortController 硬中断），
正在执行的工具调用会被从中间截断，可能造成服务端状态不一致（写操作执行到一半）。
本模块承载「软取消」信号：前端标记 → Agent 在下一个安全检查点主动退出 →
正常落库收尾（不丢已产出内容）→ 前端再发起新请求。

存储：优先 Redis（多 worker / 多实例部署下标记才能跨进程送达），Redis 不可用时
退回进程内字典（单进程部署仍可用；此时跨 worker 只能靠前端再次点击停止的硬中断兜底）。

标记值是标记时刻（毫秒时间戳），判定时与「本轮流的开始时间」比较：只有晚于本轮
开始的标记才对本轮生效，从而避免上一轮迟到的标记误杀刚启动的新一轮。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

# 标记 TTL：流异常结束（进程被杀 / 标记无人消费）时兜底回收，避免键永久残留
MARK_TTL_S = 120

# Redis 查询节流：检查点在每个 token / chunk 上都会命中，不必每次都打网络
REDIS_POLL_INTERVAL_S = 0.25

_redis: Any = None
_lock = threading.Lock()
# 进程内即时标记：本 worker 直接命中，省掉 Redis 往返（conv_id -> 标记时刻 ms）
_local_marks: dict[int, float] = {}
# 进程内结论缓存：conv_id -> (标记时刻 ms, 上次查询时刻 monotonic)
_cache: dict[int, tuple[float, float]] = {}


def bind_redis(client: Any) -> None:
    """注入全局 Redis 客户端；None 表示 Redis 不可用（退化为进程内标记）。

    由 main.py 的 lifespan 调用一次。
    """
    global _redis
    _redis = client


def backend_name() -> str:
    """当前生效的标记后端（日志/排查用）。"""
    return "redis" if _redis is not None else "in-process"


def _key(conv_id: int) -> str:
    return f"chat:soft_cancel:{conv_id}"


def _parse_mark(raw: Any) -> float:
    """解析 Redis 中的标记值，非法值按「无标记」处理。"""
    if raw is None:
        return 0.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


async def mark(conv_id: int) -> None:
    """标记某会话待软取消（幂等；重复标记以最后一次为准）。

    标记按毫秒时间戳（保留小数精度）存储：整数截断会让「与本轮开始同一毫秒」
    写下的标记被判定为早于本轮开始，从而漏掉取消。
    """
    ts_ms = time.time() * 1000
    with _lock:
        _local_marks[conv_id] = ts_ms
        _cache[conv_id] = (ts_ms, time.monotonic())
    if _redis is None:
        return
    try:
        await _redis.set(_key(conv_id), str(ts_ms), ex=MARK_TTL_S)
    except Exception as exc:
        logger.warning("软取消标记写入 Redis 失败（conv_id=%s）: %s", conv_id, exc)


async def is_cancelled(conv_id: int, since_ms: float) -> bool:
    """本轮流是否应软取消。

    Args:
        conv_id: 会话 ID。
        since_ms: 本轮流开始时刻（毫秒时间戳）；早于该时刻的标记视为上一轮残留，不生效。
    """
    now = time.monotonic()
    with _lock:
        local = _local_marks.get(conv_id)
        if local is not None and local >= since_ms:
            return True
        marked_at, checked_at = _cache.get(conv_id, (0.0, 0.0))
        # 无 Redis 或未到查询间隔：直接复用缓存结论
        if _redis is None or now - checked_at < REDIS_POLL_INTERVAL_S:
            return marked_at >= since_ms
        # 占位推进查询时刻，避免并发检查点重复打网络
        _cache[conv_id] = (marked_at, now)

    try:
        marked_at = _parse_mark(await _redis.get(_key(conv_id)))
    except Exception as exc:
        logger.warning("软取消标记读取失败（conv_id=%s）: %s", conv_id, exc)
        return False

    with _lock:
        _cache[conv_id] = (marked_at, now)
    return marked_at >= since_ms


def is_cancelled_local(conv_id: int, since_ms: float) -> bool:
    """同步判断本进程是否已标记软取消（只读进程内标记，不做 Redis 往返）。

    供无法 await 的路径使用：客户端断连（硬中断）时收尾代码运行在被取消的
    任务里，任何 await 都会立即失败，只能做同步判断。多 worker 部署下标记若
    写在其它 worker 上则读不到，此时退化为一律按「非用户打断」落库。
    """
    with _lock:
        marked = _local_marks.get(conv_id)
        if marked is not None and marked >= since_ms:
            return True
        cached = _cache.get(conv_id)
    return bool(cached and cached[0] >= since_ms)


async def clear(conv_id: int) -> None:
    """清除某会话的软取消标记（本轮收尾后调用，避免影响下一轮）。"""
    with _lock:
        _local_marks.pop(conv_id, None)
        _cache.pop(conv_id, None)
    if _redis is None:
        return
    try:
        await _redis.delete(_key(conv_id))
    except Exception as exc:
        logger.warning("软取消标记清除失败（conv_id=%s）: %s", conv_id, exc)
