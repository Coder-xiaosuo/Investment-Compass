from __future__ import annotations

import logging

from fastapi import APIRouter, Query, Request

from api.responses import BaseResponse

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/api/settings")
def settings_get() -> BaseResponse:
    """获取当前配置视图：敏感字段只会以 xxx_masked + xxx_set 返回，不暴露密文与明文。"""
    from services.settings_service import get_view
    return BaseResponse(data=get_view())


@router.put("/api/settings")
def settings_update(body: dict) -> BaseResponse:
    """局部更新配置：敏感字段传明文→存密文；传 ""→清空；传 null / 不传→保持原值。"""
    from services.settings_service import update as _settings_update
    try:
        new_v, new_view = _settings_update(body)
        return BaseResponse(data={"version": new_v, "settings": new_view})
    except Exception as exc:
        logger.error("settings update failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.post("/api/settings/test-provider")
def settings_test_provider(body: dict) -> BaseResponse:
    """测试大模型连通性：body {model?, base_url?, api_key?, ...} 可选，缺省用已保存配置。"""
    from services.settings_service import test_provider
    return BaseResponse(data=test_provider(body or {}))


@router.post("/api/settings/validate-llm")
def settings_validate_llm(body: dict) -> BaseResponse:
    """校验 LLM 参数：返回 ok + usage 明细，不写盘。"""
    from services.settings_service import validate_llm
    try:
        return BaseResponse(data=validate_llm(body or {}))
    except Exception as exc:
        logger.error("validate-llm failed: %s", exc)
        return BaseResponse(code=-1, message=str(exc), data=None)


@router.get("/api/settings/internal/full")
def settings_internal_full(
    request: Request,
    internal_token: str = Query(None, description="可选：通过 query 传递 INTERNAL_TOKEN"),
) -> BaseResponse:
    """【内部用】返回完整配置（含明文敏感字段）：要求显式配置并提供 SETTINGS_INTERNAL_TOKEN。"""
    import os as _os
    from services.settings_service import get_full_internal
    from secrets import compare_digest
    header_token = request.headers.get("x-settings-internal-token") or request.headers.get("x-internal-token")
    expected_token = _os.getenv("SETTINGS_INTERNAL_TOKEN", "")
    token = header_token or internal_token or ""
    if not expected_token or not compare_digest(token.encode(), expected_token.encode()):
        return BaseResponse(code=403, message="forbidden", data=None)
    try:
        data = get_full_internal(auth_ok=True)
        return BaseResponse(data=data)
    except PermissionError:
        return BaseResponse(code=403, message="forbidden", data=None)
