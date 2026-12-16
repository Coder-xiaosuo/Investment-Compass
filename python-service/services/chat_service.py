"""Chat orchestration. Storage and transaction boundaries live in chat_repository."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import aclosing
from typing import AsyncGenerator, Optional

from langchain_core.messages.utils import count_tokens_approximately

from services import cancel_registry
from services.chat_repository import (
    append_message, archive_conversation, create_conversation, delete_conversation,
    get_conversation, get_messages, list_conversations, rename_conversation, update_context_tokens,
)

__all__ = [
    "archive_conversation", "create_conversation", "delete_conversation", "get_conversation",
    "get_messages", "list_conversations", "rename_conversation",
    "stream_agent_reply", "resume_agent_reply",
]

logger = logging.getLogger(__name__)


def _estimate_tokens(content: str) -> int:
    """估算单条消息的 token 数。

    与 deepagents SummarizationMiddleware 的默认 token_counter
    （langchain_core 的 count_tokens_approximately）保持同一口径，
    保证前端展示的会话 token 用量与后端自动压缩的触发阈值可对得上。
    """
    if not content:
        return 0
    try:
        return int(count_tokens_approximately([content]))
    except Exception:
        # 兜底：按字符估算（中英文混合场景约 2 字符/token）
        return max(1, len(content) // 2)


def _sse_event(data: dict) -> str:
    """构造 SSE 事件字符串。"""
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _persist_assistant_turn(
    conv_id: int,
    full_content: str,
    trace: list[dict],
    subagent_result: dict | None,
    card_symbol: str,
    card_stock_name: str,
    card_subagent: str,
    context_tokens: Optional[int],
    usage_total_tokens: Optional[int],
    user_interrupted: bool = False,
) -> bool:
    """落库助手消息（含复合卡片）、上下文占用与决策报告。

    **全同步实现**：正常结束与「客户端断连」两条路径共用。断连路径在
    asyncio.CancelledError 的 finally 中调用，此时任何 await 都会被立即取消，
    因此这里刻意不使用 await。

    Args:
        user_interrupted: 本轮是否由用户主动打断（软取消）。True 时在 card_data
            上打标，前端据此在该条消息气泡下渲染「用户手动中断」提醒。

    Returns:
        是否实际落库了助手消息（无内容时返回 False，调用方据此决定后续动作）。
    """
    if not full_content:
        return False

    content_type = "text"
    card_data = None
    if subagent_result or trace:
        content_type = "composite_decision"
        # trace_id 由 TA 子 Agent 一次生成，随 subagent_result 回传，
        # 用于报告文件幂等命名与前端定位同一次决策
        card_data = _build_composite_card_data(
            subagent_result, trace, card_symbol, card_stock_name, card_subagent
        )
    if user_interrupted:
        card_data = {**(card_data or {}), "user_interrupted": True}

    append_message(
        conv_id,
        "assistant",
        full_content,
        content_type,
        card_data=card_data,
        # 优先用真实模型 total_tokens（含子 Agent 往返），降级用文本估算
        token_count=usage_total_tokens or _estimate_tokens(full_content),
    )

    # 落库真实上下文占用（最后一次模型调用的 input_tokens）
    if context_tokens is not None:
        try:
            update_context_tokens(conv_id, context_tokens)
        except Exception as e:
            logger.warning("更新 context_tokens 失败: %s", e)

    # 报告落盘（失败仅告警）；用稳定 trace_id 命名保证重放收敛
    if content_type == "composite_decision" and card_data:
        try:
            from services.report_service import write_decision_report
            write_decision_report(full_content, card_data, card_data.get("trace_id"))
        except Exception:
            logger.warning("write_decision_report failed", exc_info=True)

    return True


def _finalize_cancelled_stream(thread_id: str | None, interrupted: bool) -> None:
    """客户端断连收尾：更新线程状态（全同步，可在 finally 中调用）。

    - 已产出 HITL 中断 → 维持 INTERRUPTED（用户仍需决策，可直接 resume）
    - 否则 → CANCELLED（本轮未跑完，不可 resume，避免污染 resume 目标）
    """
    if not thread_id:
        return
    from services import thread_service

    try:
        if interrupted:
            thread_service.mark_interrupted(thread_id)
        else:
            thread_service.mark_cancelled(thread_id)
        logger.info(
            "断连收尾：thread_id=%s status=%s",
            thread_id,
            "INTERRUPTED" if interrupted else "CANCELLED",
        )
    except Exception as e:
        logger.warning("断连收尾失败（thread_id=%s）: %s", thread_id, e)


def _build_composite_card_data(
    subagent_result: dict | None,
    trace: list[dict],
    card_symbol: str,
    card_stock_name: str,
    card_subagent: str,
) -> dict | None:
    """组装 composite_decision 的 card_data（决策卡片完整结构）。

    - 基础字段：symbol / stock_name / subagent / analysis_trace / result / trace_id
    - 卡片字段（TA merge_node 已把 va_summary/pa_result/fusion 附进
      structured_response，此处扁平化为前端 DecisionCard 期望的形态）：
      value_assessment（估值评分）/ pa_analysis（PA 技术面）/ fusion（融合决策）
    """
    if not (subagent_result or trace):
        return None
    card_trace_id = subagent_result.get("trace_id", "") if subagent_result else ""
    card_data: dict = {
        "symbol": card_symbol or None,
        "stock_name": card_stock_name or None,
        "subagent": card_subagent or None,
        "analysis_trace": trace,
        "result": subagent_result,
        "trace_id": card_trace_id or None,
    }
    if subagent_result:
        va_summary = subagent_result.get("va_summary") or {}
        card_data["value_assessment"] = {
            "final_score": va_summary.get("final_score") if va_summary.get("final_score") is not None else va_summary.get("score"),
            "final_level": va_summary.get("final_level"),
            "blocked": bool(va_summary.get("blocked")),
            "warnings": va_summary.get("warnings", []),
            "summary": va_summary.get("summary", ""),
        }
        card_data["pa_analysis"] = {
            "card_data": {
                "direction": subagent_result.get("direction"),
                "trade_confidence": round((subagent_result.get("confidence") or 0) * 100) if subagent_result.get("confidence") is not None else None,
            }
        }
        card_data["fusion"] = subagent_result.get("fusion") or {}
    return card_data


async def stream_agent_reply(
    conv_id: int,
    user_content: str,
    thread_id: str | None = None,
    chunk_size: int = 8,
    interval_s: float = 0.015,
) -> AsyncGenerator[str, None]:
    """流式对话回复：存用户消息 → 流式主 Agent 回复 → 存助手消息。

    Args:
        conv_id: 会话 ID。
        user_content: 用户输入。
        thread_id: langgraph 线程 ID（HITL resume 用）；为 None 时调用
            thread_service.create_thread 为该会话创建新线程。
        chunk_size: 每个 SSE chunk 聚合的 token 数（默认 8）。
        interval_s: chunk 间最小间隔秒（默认 15ms）。

    Yields:
        SSE 事件字符串（均为 JSON）：
        - {"type": "chunk", "chunk": 主 Agent 回复文本片段}
        - {"type": "subagent_started", "subagent": ..., "task_id": ...}
        - {"type": "subagent_completed", "subagent": ..., "task_id": ...}
        - {"type": "subagent_result", "subagent": ..., "task_id": ...,
           "result": 子 Agent 结构化结果（可选）}
        - {"type": "stage", "subagent": ..., "stage": "technical",
           "status": "started"|"done", "direction"?: 方向,
           "stock_code"?: 代码, "stock_name"?: 名称}
          （仅 technical_analysis 子 Agent 内部阶段事件；估值阶段进度由
           subagent_started / subagent_completed(value_assessment) 承担，
           不产出 stage 事件）
        - {"type": "interrupt", "data": HITLRequest, "thread_id": 线程 ID}
          （HITL 中断：估值完成征求用户决策，前端据此展示决策 UI 并调
           /resume 续流）
        - {"done": true}（结束）
        - {"type": "cancelled"}
          软取消命中：用户在本轮进行中发来新消息，本轮在安全检查点主动退出。
          与硬中断（abort）不同，这里已产出内容照常落库、连接不断，随后正常发 done。

    流结束时按中断状态落库线程状态：interrupt → INTERRUPTED，否则 DONE。
    结束前会把 analysis_trace 与结构化结果合并进 assistant 消息的
    card_data（content_type="composite_decision"），供历史回放渲染。

    客户端断连（abort / 网络中断 / 关页面）时 generator 被取消，此时在
    finally 中全同步落库已产出内容，并将线程标记为 CANCELLED：它与 HITL 的
    INTERRUPTED 严格区分，不可作为 resume 目标，从而保证前端刷新后不丢整轮结果。
    """
    # 1. 存用户消息 + 自动更新标题
    append_message(conv_id, "user", user_content, token_count=_estimate_tokens(user_content))

    # 软取消基准：只有晚于本轮开始的标记才算本轮的有效取消信号，
    # 避免上一轮迟到的标记误杀刚启动的新一轮
    round_started_at_ms = time.time() * 1000

    # 2. 获取会话绑定的 Agent 线程（方案 C：会话与线程一对一，
    #    跨轮对话在同一线程上延续，HITL resume 依赖该 thread_id）
    from services import thread_service
    if not thread_id:
        try:
            thread_id = thread_service.get_or_create_thread(conv_id)
        except Exception as e:
            # 线程表写入失败（如 DB 不可用）时降级：agent 层会自生成
            # 临时 thread_id，但该线程无法被持久化/resume
            logger.warning("get_or_create_thread 失败，本线程无法 resume: %s", e)
            thread_id = None

    async with aclosing(_stream_turn(conv_id, user_content, thread_id, chunk_size, interval_s, round_started_at_ms)) as stream:
        async for frame in stream:
            yield frame


async def resume_agent_reply(
    conversation_id: int,
    decisions: list[dict],
    chunk_size: int = 8,
    interval_s: float = 0.015,
) -> AsyncGenerator[str, None]:
    """恢复 HITL 中断的分析流：提交用户决策后 SSE 续流。

    从 agent_threads 表取该会话最近一条 INTERRUPTED 线程，用
    ``Command(resume={"decisions": decisions})`` 续流同一线程。

    Args:
        conversation_id: 会话 ID。
        decisions: 用户决策列表，如 [{"type": "approve"}] /
            [{"type": "reject"}] / [{"type": "respond", "content": ...}]。
        chunk_size: 每个 SSE chunk 聚合的 token 数（默认 8）。
        interval_s: chunk 间最小间隔秒（默认 15ms）。

    Yields:
        与 stream_agent_reply 相同格式的 SSE 事件字符串。
        无中断线程时产出 {"type": "error", "message": ...} 后结束。
    """
    from services import thread_service

    # 1. 定位可续流线程（优先会话绑定线程，其次最近 INTERRUPTED）；
    #    无则产出错误事件并结束
    thread_id = thread_service.get_resumable_thread(conversation_id)
    if not thread_id:
        yield _sse_event({
            "type": "error",
            "message": "没有可恢复的中断分析，请重新发起分析",
        })
        return

    async with aclosing(_stream_turn(
        conversation_id, "", thread_id, chunk_size, interval_s, time.time() * 1000, decisions,
    )) as stream:
        async for frame in stream:
            yield frame


async def _stream_turn(
    conv_id: int, user_content: str, thread_id: str | None, chunk_size: int,
    interval_s: float, round_started_at_ms: float, decisions: list[dict] | None = None,
) -> AsyncGenerator[str, None]:
    """Initial and resumed streams share event delivery and persistence.

    A resumed turn interrupted again must wait for the next decision before saving.
    """
    from services import thread_service
    from agents.main_agent import astream_agent_events

    buffer: list[str] = []
    full_parts: list[str] = []
    trace: list[dict] = []
    subagent_result: dict | None = None
    card_symbol = ""
    card_stock_name = ""
    card_subagent = ""
    interrupted = False
    # 软取消命中标记：用户在本轮进行中发来新消息 → 检查点主动退出（非 abort）
    soft_cancelled = False
    # 真实上下文用量：来自 agent 层 usage 事件（最后一次模型调用），
    # 用于落库 conversation.context_tokens 与 assistant 消息 token_count。
    context_tokens: Optional[int] = None
    usage_total_tokens: Optional[int] = None
    # 客户端断连标记：finally 中据此决定是否执行断连落库收尾
    cancelled = False

    try:
        async for event in astream_agent_events(
            user_content,
            thread_id=thread_id,
            resume_decisions=decisions,
            should_stop=lambda: cancel_registry.is_cancelled(conv_id, round_started_at_ms),
        ):
            if event.get("type") == "cancelled":
                # 软取消命中：先把待发 token 冲刷掉（内容不丢），再透传取消事件。
                # 不抛异常 → 后续正常走落库与 done，连接保持可用。
                soft_cancelled = True
                if buffer:
                    yield _sse_event({"type": "chunk", "chunk": "".join(buffer)})
                    buffer.clear()
                yield _sse_event(event)
                continue
            if event.get("type") == "token":
                full_parts.append(event["content"])
                buffer.append(event["content"])
                if len(buffer) >= chunk_size:
                    yield _sse_event({"type": "chunk", "chunk": "".join(buffer)})
                    buffer.clear()
                    await asyncio.sleep(interval_s)
            elif event.get("type") == "usage":
                # 真实模型用量：最后一次调用的上下文量
                context_tokens = event.get("input_tokens") or context_tokens
                usage_total_tokens = event.get("total_tokens") or usage_total_tokens
                # 透传前端（实时刷新上下文占用）
                yield _sse_event(event)
            elif event.get("type") == "done":
                # agent 层结束事件：记录是否因 HITL 中断结束（不透传，
                # 统一由本函数结尾发 {"done": true}，保持前端兼容）
                interrupted = bool(event.get("interrupted", False))
            else:
                # 收集持久化所需数据（analysis_trace / 结构化结果）
                if event.get("type") == "stage":
                    if event.get("status") == "done":
                        entry: dict = {"stage": event.get("stage"), "status": "done"}
                        if event.get("score") is not None:
                            entry["score"] = event["score"]
                        if event.get("direction") is not None:
                            entry["direction"] = event["direction"]
                        trace.append(entry)
                    if event.get("stock_code"):
                        card_symbol = card_symbol or event["stock_code"]
                    if event.get("stock_name"):
                        card_stock_name = card_stock_name or event["stock_name"]
                    if event.get("subagent"):
                        card_subagent = card_subagent or event["subagent"]
                elif event.get("type") == "subagent_result":
                    subagent_result = event.get("result")
                    if event.get("subagent"):
                        card_subagent = event["subagent"]
                    if subagent_result:
                        card_symbol = card_symbol or subagent_result.get("stock_code", "")
                        card_stock_name = card_stock_name or subagent_result.get("stock_name", "")

                # 非 token 事件：先冲刷待发 token，再透传
                if buffer:
                    yield _sse_event({"type": "chunk", "chunk": "".join(buffer)})
                    buffer.clear()
                    await asyncio.sleep(interval_s)
                # HITL 中断事件必须带 thread_id，供前端 resume 使用
                if event.get("type") == "interrupt" and thread_id:
                    event = {**event, "thread_id": thread_id}
                yield _sse_event(event)
        if buffer:
            yield _sse_event({"type": "chunk", "chunk": "".join(buffer)})
            buffer.clear()
            await asyncio.sleep(interval_s)
    except (asyncio.CancelledError, GeneratorExit):
        # 客户端断连（abort / 网络中断 / 关闭页面）或服务端取消：向上传播，
        # 但先经 finally 把已产出内容落库，避免刷新后整轮结果蒸发。
        # - CancelledError：ASGI 取消响应任务时抛出
        # - GeneratorExit：服务器关闭/回收生成器时抛出
        # 两者都继承 BaseException，下面的 except Exception 抓不到。
        cancelled = True
        raise
    except Exception as e:
        status = getattr(e, "status_code", None)
        message = {
            401: "模型密钥无效，请检查系统设置。",
            402: "模型账户余额不足，请核对账户额度后重试。",
            429: "模型服务达到请求或额度限制，请稍后重试。",
        }.get(status, "模型调用失败，请检查服务配置后重试。")
        if str(e) == "MODEL_UNCONFIGURED":
            message = "尚未配置模型密钥，请先在系统设置中配置。"
        logger.error("模型调用失败 %s HTTP %s", type(e).__name__, status)
        if thread_id:
            try:
                thread_service.mark_cancelled(thread_id)
            except Exception as cleanup_error:
                logger.warning("更新失败线程状态时发生异常 %s", type(cleanup_error).__name__)
        if buffer:
            yield _sse_event({"type": "chunk", "chunk": "".join(buffer)})
        yield _sse_event({"type": "chunk", "chunk": message, "error": True, "status": status})
        yield _sse_event({"done": True, "failed": True})
        return
    finally:
        if cancelled:
            # 断连分支内任何 await 都会被立即取消，因此此处只用全同步实现。
            # user_interrupted 走同步标记读取：硬中断若由「打断等待期间再次点击」
            # 触发，此前已写入软取消标记，据此仍能在消息上打上「用户手动中断」。
            try:
                if not (decisions is not None and interrupted) and _persist_assistant_turn(
                    conv_id,
                    "".join(full_parts),
                    trace,
                    subagent_result,
                    card_symbol,
                    card_stock_name,
                    card_subagent,
                    context_tokens,
                    usage_total_tokens,
                    user_interrupted=cancel_registry.is_cancelled_local(
                        conv_id, round_started_at_ms
                    ),
                ):
                    logger.info("断连落库完成：conversation_id=%s", conv_id)
            except Exception as e:
                logger.warning("断连落库失败（conversation_id=%s）: %s", conv_id, e)
            _finalize_cancelled_stream(thread_id, interrupted)

    # 3. 存助手消息（若主 Agent 有输出）；有 trace/结果时落复合卡片数据
    if not (decisions is not None and interrupted) and _persist_assistant_turn(
        conv_id,
        "".join(full_parts),
        trace,
        subagent_result,
        card_symbol,
        card_stock_name,
        card_subagent,
        context_tokens,
        usage_total_tokens,
        user_interrupted=soft_cancelled,
    ):
        # 4.6 经验写回路异步触发（复盘→提升，失败不影响响应）
        try:
            from services.experience_loop_service import run_experience_loop
            asyncio.create_task(asyncio.to_thread(run_experience_loop))
        except Exception:
            logger.warning("experience loop trigger failed", exc_info=True)

    # 3.5 软取消收尾：清除标记（避免影响下一轮；标记带时间戳，残留也无害，
    #     这里清得更干净），线程按「本轮未跑完」标记为 CANCELLED
    if soft_cancelled:
        await cancel_registry.clear(conv_id)
        logger.info("软取消收尾：conversation_id=%s thread_id=%s", conv_id, thread_id)

    # 4. 线程状态落库：中断 → INTERRUPTED（可 resume），软取消/断连 → CANCELLED，
    #    否则 → DONE
    if thread_id:
        try:
            if interrupted:
                thread_service.mark_interrupted(thread_id)
            elif soft_cancelled:
                thread_service.mark_cancelled(thread_id)
            else:
                thread_service.mark_done(thread_id)
        except Exception as e:
            logger.warning("更新线程状态失败（thread_id=%s）: %s", thread_id, e)

    # 5. 结束事件
    yield _sse_event({"done": True})
