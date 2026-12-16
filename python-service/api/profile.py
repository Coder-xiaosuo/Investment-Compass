from __future__ import annotations


from fastapi import APIRouter
from pydantic import BaseModel

from api.responses import BaseResponse
router = APIRouter()


class PreferencesInitRequest(BaseModel):
    risk_preference: str = ""
    decision_style: str = ""
    watch_sectors: str = ""
    watch_stocks: str = ""
    analysis_depth: str = ""


@router.get("/api/preferences")
def get_preferences() -> BaseResponse:
    """读取偏好记忆：是否已初始化 + 各分区内容（前端据此决定是否弹问卷）。"""
    from services.preferences_service import get_preferences

    return BaseResponse(data=get_preferences())


@router.post("/api/preferences")
def init_preferences(req: PreferencesInitRequest) -> BaseResponse:
    """新用户问卷提交：初始化偏好记忆文件（覆盖式，写前备份 .bak）。"""
    from services.preferences_service import init_preferences

    content = init_preferences(req.model_dump())
    if not content:
        return BaseResponse(code=1, message="偏好初始化失败", data=None)
    return BaseResponse(data={"path": "memories/preferences.md", "content": content})


# ── /api/style_profile — 投资风格画像（6 维度雷达图）───────────────────────

@router.get("/api/style_profile")
def get_style_profile(user_id: str = "default") -> BaseResponse:
    """读取用户投资风格画像雷达图数据。

    Returns:
        RadarProfile dict，含 6 个维度的 score/label + summary。
    """
    from services.style_profiler import get_radar_profile
    return BaseResponse(data=get_radar_profile(user_id).model_dump())


@router.post("/api/style_profile/cold_start")
def cold_start_style(
    payload: dict,
    user_id: str = "default",
) -> BaseResponse:
    """新用户冷启动问卷初始化画像（一次性 12 题）。

    Body:
        {"answers": [
            {"question_id": "q01", "selected_label": "A"},
            {"question_id": "q02", "selected_label": "C"},
            ... 共 12 题
        ]}
    """
    from services.style_profiler import cold_start_init
    answers = payload.get("answers", [])
    if not answers or len(answers) < 6:
        return BaseResponse(code=1, message="answers 至少 6 题", data=None)
    result = cold_start_init(user_id, answers)
    return BaseResponse(data=result)


@router.get("/api/style_profile/questions")
def list_cold_start_questions() -> BaseResponse:
    """列出冷启动题库全部 12 道问卷题（前端展示问卷用）。"""
    import json
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "data" / "investment_styles.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return BaseResponse(data={
        "cold_start_questions": data.get("cold_start_questions", []),
        "dimensions": data["dimensions"],
    })


@router.post("/api/style_profile/observe")
def observe_feedback_endpoint(
    payload: dict,
    user_id: str = "default",
) -> BaseResponse:
    """手动触发一次 HITL 反馈观察（调试/前端预览用）。

    生产环境由 main_agent.astream_agent_events 在 resume 时自动调用，
    无需前端显式调用此接口。

    Body:
        {
            "thread_id": "xxx",
            "advice_summary": "估值分85, PE=50, 建议进入技术分析",
            "advice_data": {"valuation_score": 85, "pe": 50, "action": "进入技术分析"},
            "user_action": "respond",
            "user_response": "PE太高了，等回调再买"
        }
    """
    from services.style_profiler import observe_feedback
    result = observe_feedback(
        user_id=user_id,
        thread_id=payload.get("thread_id", ""),
        advice_summary=payload.get("advice_summary", ""),
        advice_data=payload.get("advice_data", {}),
        user_action=payload.get("user_action", ""),
        user_response=payload.get("user_response", ""),
    )
    return BaseResponse(data=result)
