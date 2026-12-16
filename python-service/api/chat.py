from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from api.responses import BaseResponse
from services import cancel_registry
from services import chat_service as chat_svc

logger = logging.getLogger(__name__)
router = APIRouter()


class ConversationRequest(BaseModel):
    title: str = "新会话"
    kind: str = "analysis"  # analysis=主控台 / panel=右侧对话栏


class SendMessageRequest(BaseModel):
    content: str


class ResumeRequest(BaseModel):
    decisions: list[dict[str, Any]]


@router.post("/api/chat/conversation")
def create_conversation(req: ConversationRequest):
    try:
        conv = chat_svc.create_conversation(req.title, req.kind)
        return BaseResponse(data=conv)
    except Exception as exc:
        logger.error("create_conversation failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.get("/api/chat/conversation/list")
def list_conversations(
    status: int = Query(1, description="会话状态：1-活跃 2-归档"),
    kind: str | None = Query(None, description="会话类型：analysis-主控台 / panel-右侧对话；不传=全部"),
):
    try:
        convs = chat_svc.list_conversations(status, kind)
        return BaseResponse(data=convs)
    except Exception as exc:
        logger.error("list_conversations failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.put("/api/chat/conversation/{conv_id}/title")
def rename_conversation(conv_id: int, req: ConversationRequest):
    """重命名会话标题（右侧对话栏顶部 ✎ 编辑；主控台侧边栏亦可复用）。"""
    try:
        success = chat_svc.rename_conversation(conv_id, req.title)
        if not success:
            return BaseResponse(code=404, message="会话不存在", data=None)
        return BaseResponse(data={"id": conv_id, "title": req.title})
    except Exception as exc:
        logger.error("rename_conversation failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.get("/api/chat/conversation/{conv_id}")
def get_conversation(conv_id: int):
    try:
        conv = chat_svc.get_conversation(conv_id)
        if conv is None:
            return BaseResponse(code=404, message="会话不存在", data=None)
        return BaseResponse(data=conv)
    except Exception as exc:
        logger.error("get_conversation failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.put("/api/chat/conversation/{conv_id}/archive")
def archive_conversation(conv_id: int):
    try:
        success = chat_svc.archive_conversation(conv_id)
        if not success:
            return BaseResponse(code=404, message="会话不存在", data=None)
        return BaseResponse(data={"id": conv_id, "status": 2})
    except Exception as exc:
        logger.error("archive_conversation failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.delete("/api/chat/conversation/{conv_id}")
def delete_conversation(conv_id: int):
    try:
        success = chat_svc.delete_conversation(conv_id)
        if not success:
            return BaseResponse(code=404, message="会话不存在", data=None)
        return BaseResponse(data={"id": conv_id, "deleted": True})
    except Exception as exc:
        logger.error("delete_conversation failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.get("/api/chat/conversation/{conv_id}/message")
def get_messages(
    conv_id: int,
    page: int | None = Query(None, ge=1, description="兼容旧版从最早一页查询"),
    before: int | None = Query(None, ge=1, description="仅返回该序号之前的消息，默认取最新一页"),
    pageSize: int = Query(50, ge=1, le=100, description="每页条数"),
):
    try:
        result = chat_svc.get_messages(conv_id, page, pageSize, before)
        return BaseResponse(data=result)
    except Exception as exc:
        logger.error("get_messages failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.post("/api/chat/conversation/{conv_id}/message/stream")
async def stream_message(conv_id: int, req: SendMessageRequest):
    """流式对话：SSE 逐块输出主 Agent 回复。"""
    from fastapi.responses import StreamingResponse

    return StreamingResponse(
        chat_svc.stream_agent_reply(conv_id, req.content),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/chat/conversation/{conv_id}/interrupt")
async def interrupt_stream(conv_id: int):
    """软取消该会话正在进行的流。

    与前端 AbortController 的「硬中断」严格区分：
    - 软取消：不断开连接，只写一个协作标记，Agent 在下一个安全检查点主动退出，
      已产出内容照常落库，写操作不会被截成两半；旧流随后以 done 正常结束。
    - 硬中断：前端直接 abort，服务端在 CancelledError 的 finally 中兜底落库。
    """
    try:
        await cancel_registry.mark(conv_id)
        return BaseResponse(data={"conversation_id": conv_id, "soft_cancelled": True})
    except Exception as exc:
        logger.error("interrupt_stream failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.post("/api/chat/{conversation_id}/resume")
async def resume_message(conversation_id: int, req: ResumeRequest):
    """恢复 HITL 中断的分析流：提交用户决策后 SSE 续流。

    body: {"decisions": [{"type": "approve"|"reject"|"respond", ...}]}
    事件格式与 /message/stream 一致（chunk / stage / interrupt / done 等）。
    """
    from fastapi.responses import StreamingResponse

    return StreamingResponse(
        chat_svc.resume_agent_reply(conversation_id, req.decisions),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
