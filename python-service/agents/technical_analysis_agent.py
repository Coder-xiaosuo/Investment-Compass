"""
Technical Analysis CompiledSubAgent — A 股技术分析子 Agent。

通过 CompiledSubAgent 机制注册到主 Agent。内部是一个 LangGraph（Pa_Agent
两阶段编排：市场诊断 → 交易决策）：
  1. parse_node:           解析输入（JSON 或自然语言）→ 获取 K 线 → 算法计算市场数据  (纯函数)
  2. features_node:        pa_features 渲染程序结构特征文本（客观锚点）  (纯函数)
  3. stage1_node:          Stage1 市场诊断（LLM）：特征 + K 线摘要 → MarketDiagnosis  (1 次 LLM)
  4. load_strategies:      按《市场诊断框架》静态路由表选策略文件（pa_strategy_router）(纯函数)
  5. inject_experience:    从经验库检索相似历史案例（含失败反例）注入 state  (读侧经验闭环)
  6. pa_node:              Stage2 交易决策（LLM）：诊断 + 特征 + 策略 + 经验 → TechnicalResult  (1 次 LLM)
  7. merge_node:           合并结果，设置 structured_response 返回主 Agent

估值（value_assessment）由主 Agent 先行委派，其摘要（va_summary）随输入 JSON
传入本 Agent，仅作为背景信息与决策落库使用，不参与技术分析计算。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from deepagents import CompiledSubAgent
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.graph import END, StateGraph
from langgraph.graph.message import MessagesState

from agents.pa_agent import MarketDiagnosis, TechnicalResult
from agents.pa_strategy_router import (
    decision_gating_note,
    describe_files,
    route_strategy_files,
)
from shared.config import get_llm, settings
from shared.utils import generate_trace_id

logger = logging.getLogger(__name__)

# ── Prompt 目录（策略 .txt 文件位置） ──────────────────────────────────────────
# 策略路由（状态/形态 → 文件）在 agents/pa_strategy_router.py，本模块只负责读文件。
_PROMPT_DIR = Path(__file__).parent.parent / "pa_analyzer" / "prompts"


# ── State ────────────────────────────────────────────────────────────────────


class InvestmentState(MessagesState):
    """LangGraph 状态，必须包含 ``messages`` 键。"""

    stock_code: str = ""
    stock_name: str = ""
    market_data: dict = {}  # _compute_market_data() 的算法输出
    va_summary: dict = {}  # 估值摘要（主 Agent 两阶段编排传入，含 score/final_level/summary/reason）
    pa_result: dict = {}  # 技术分析结果（含 direction / confidence）
    strategy_text: str = ""  # 加载的策略文本
    experience_refs: str = ""  # 经验库检索到的历史经验文本（读侧注入，空串兜底）
    backtest_mode: bool = False  # LLM 回测模式：禁用经验注入与决策落库
    trace_id: str = ""  # 决策幂等键：parse_node 一次生成，贯穿落库/报告
    structured_response: Any = None  # CompiledSubAgent 返回给父 Agent
    # ── Pa_Agent 两阶段编排新增字段 ──
    bars: list = []  # parse_node 存的 KlineBar 列表（newest-first，索引0=最新）
    features_text: str = ""  # pa_features 渲染的结构特征文本
    stage1_diagnosis: dict = {}  # MarketDiagnosis.model_dump()


# ── 工具函数 ──────────────────────────────────────────────────────────────────


def _load_txt(filename: str) -> str:
    """加载策略 .txt 文件内容。"""
    path = _PROMPT_DIR / filename
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        logger.warning("Strategy file not found: %s", path)
        return f"[{filename} not found]"


def _strip_code_fence(text: str) -> str:
    """剥离 LLM 输出中可能包裹 JSON 的 markdown 代码块围栏。

    参考 agents/value_assessment_agent.py 的 `_strip_code_fence` 写法。
    """
    s = (text or "").strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[-1] if "\n" in s else s[3:]
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    return s.strip()


def _kline_subset_json(market_data: dict) -> str:
    """取市场数据中给 LLM 的关键子集（kline_summary/trend/structure）序列化。"""
    subset = {
        k: market_data[k]
        for k in ("kline_summary", "trend", "structure")
        if market_data.get(k)
    }
    return json.dumps(subset, ensure_ascii=False, default=str)


def _coerce_diagnosis_json(parsed: dict) -> dict:
    """把 LLM 输出的 MarketDiagnosis JSON 规范化到 schema 兼容形态。

    常见偏差：support_levels/resistance_levels 输出为数值列表（应转字符串）、
    diagnosis_confidence 输出为浮点（应转整数）。schema 本身保持不变。
    """
    for key in ("support_levels", "resistance_levels"):
        vals = parsed.get(key)
        if isinstance(vals, list):
            parsed[key] = [str(v) for v in vals]
        elif not isinstance(vals, list):
            parsed[key] = []
    conf = parsed.get("diagnosis_confidence")
    if isinstance(conf, float):
        parsed["diagnosis_confidence"] = int(round(conf))
    return parsed


def _coerce_technical_json(parsed: dict, state: InvestmentState) -> dict:
    """把 LLM 输出的 TechnicalResult JSON 规范化到 schema 兼容形态。

    常见偏差：缺 stock_code/stock_name（程序侧已知，直接补全）、
    support/resistance 输出为列表（回退算法支撑阻力）、
    signals 输出为 dict（扁平化为字符串数组）。schema 本身保持不变。
    """
    parsed["stock_code"] = _get_stock_code(state)
    parsed["stock_name"] = _get_stock_name(state)

    # support/resistance 若输出为列表（常见误用），回退到算法计算的关键价位
    sr = (state.get("market_data") or {}).get("support_resistance") or {}
    for key, algo_key in (("support", "nearest_support"), ("resistance", "nearest_resistance")):
        val = parsed.get(key)
        if isinstance(val, list):
            parsed[key] = sr.get(algo_key)

    # signals 若输出为 dict（按方向分组），扁平化为字符串数组
    signals = parsed.get("signals")
    if isinstance(signals, dict):
        flat: list[str] = []
        for v in signals.values():
            if isinstance(v, list):
                flat.extend(str(x) for x in v)
            else:
                flat.append(str(v))
        parsed["signals"] = flat

    # estimated_win_rate 若输出为小数（如 0.62 表示 62%），转为 0-100 整数
    ew = parsed.get("estimated_win_rate")
    if isinstance(ew, float):
        parsed["estimated_win_rate"] = int(round(ew * 100)) if ew < 1 else int(round(ew))
    return parsed


# ── 节点函数 ──────────────────────────────────────────────────────────────────


def _extract_user_input(state: InvestmentState) -> str:
    """从 messages 中提取用户输入，兼容 message 对象和 dict。

    langchain_core 的 HumanMessage 没有 ``role`` 属性（type='human'），
    因此不能依赖 ``getattr(m, 'role') == 'user'`` 判断。
    """
    msgs = state.get("messages", [])
    if not msgs:
        return ""

    for m in reversed(msgs):
        if isinstance(m, dict):
            if m.get("role") in ("user", "human"):
                return str(m.get("content", ""))
        else:
            mtype = getattr(m, "type", "")
            if mtype in ("human", "user"):
                return str(getattr(m, "content", "") or "")

    # 兜底：取最后一条消息的内容
    last = msgs[-1]
    if isinstance(last, dict):
        return str(last.get("content", ""))
    return str(getattr(last, "content", "") or "")


def parse_node(state: InvestmentState) -> dict:
    """解析输入 → 获取K线 → 算法计算市场数据。

    输入约定：用户消息可以是 JSON 字符串
    ``{"stock_identifier": "600519 贵州茅台", "va_summary": {"score": 80, ...}}``，
    先尝试 json.loads 解析，成功则取 stock_identifier 与 va_summary 存入 state；
    解析失败回退原文本提取股票（_extract_user_input / extract_stock_identifier）。
    """
    from agents.pa_agent import _compute_market_data
    from agents.stock_utils import extract_stock_identifier, resolve_symbol
    from services.research_data import ResearchData

    # 从 messages 提取用户输入
    user_msg = _extract_user_input(state).strip()
    if not user_msg:
        return {
            "stock_code": "",
            "stock_name": "",
            "structured_response": {"error": True, "error_message": "未识别到用户输入"},
        }

    # 尝试 JSON 解析（主 Agent 两阶段编排传入估值摘要；回测模式额外支持 as_of）
    va_summary: dict = {}
    as_of: str | None = None
    try:
        parsed = json.loads(user_msg)
        if not (isinstance(parsed, dict) and parsed.get("stock_identifier")):
            raise ValueError("非预期 JSON 结构")
        stock_identifier = str(parsed["stock_identifier"])
        va_summary = parsed.get("va_summary") or {}
        # 回测模式：历史时点（YYYY-MM-DD），仅取该日及之前的 K 线
        as_of = parsed.get("as_of") or None
        # 规范化标识：如 "600519 贵州茅台" → "600519"
        extracted = extract_stock_identifier(stock_identifier)
        if extracted:
            stock_identifier = extracted
    except (json.JSONDecodeError, ValueError):
        # 回退：从自然语言句子中提取股票标识
        stock_identifier = extract_stock_identifier(user_msg)

    if state.get("backtest_mode") and not as_of:
        raise ValueError("回测必须提供历史日期")
    code = stock_identifier if as_of else resolve_symbol(stock_identifier)
    if not code:
        return {
            "stock_code": "",
            "stock_name": "",
            "structured_response": {"error": True, "error_message": f"无法识别股票: {user_msg}"},
        }

    # 获取 K 线（回测模式按 as_of 截断，避免未来信息）
    bar_count = 100
    data = ResearchData(code, as_of)
    bars = data.technical_bars(bar_count)
    if not bars:
        return {
            "stock_code": code,
            "stock_name": "",
            "structured_response": {"error": True, "error_message": f"无法获取 {code} 的 K 线数据"},
        }

    # 算法计算
    market_data = _compute_market_data(bars)
    market_data["stock_code"] = code
    market_data["last_close"] = float(bars[0].close)

    stock_name = ""
    if not as_of:
        from services.stock_metadata_service import search_stocks
        try:
            matches = search_stocks(code, limit=1)
            if matches:
                stock_name = matches[0].get("stockName") or ""
        except Exception as exc:
            logger.warning("读取证券名称失败 %s", exc)

    return {
        "stock_code": code,
        "stock_name": stock_name,
        "market_data": market_data,
        "backtest_mode": bool(as_of),
        "va_summary": va_summary,
        "bars": bars,  # newest-first KlineBar 列表，供 features_node 渲染结构特征
        # 唯一一处生成决策幂等键：本次分析从此刻起 trace_id 固定，
        # 决策卡片落库（upsert）、报告文件命名均复用同一值
        "trace_id": generate_trace_id(),
    }


def _get_stock_code(state: InvestmentState) -> str:
    """安全获取股票代码，支持节点间状态传递。"""
    return state.get("stock_code", "") or ""


def _get_stock_name(state: InvestmentState) -> str:
    """安全获取股票名称。"""
    return state.get("stock_name", "") or ""


def _stream_stage_event(stage: str, status: str, **extra) -> None:
    """发送子 Agent 阶段自定义事件（langgraph custom stream update）。

    父级 `astream(stream_mode="custom", subgraphs=True)` 会收到
    ``{"event": "stage", "subagent": "technical_analysis", "stage": ..., "status": ...}``，
    供前端分阶段展示（技术分析中）。
    """
    from langgraph.config import get_stream_writer

    try:
        writer = get_stream_writer()
        writer({
            "event": "stage",
            "subagent": "technical_analysis",
            "stage": stage,
            "status": status,
            **extra,
        })
    except Exception:
        # 非流式调用（如 ainvoke）下 writer 不可用，静默忽略
        pass


def features_node(state: InvestmentState) -> dict:
    """程序结构特征：把 K 线 bars 渲染成 pa_features 特征文本（LLM 客观锚点）。

    惰性 import pa_features（从_bars 构造 KlineFrame → render_all_features 渲染）。
    无 bars 或渲染失败时返回空串并告警，绝不阻塞主流程。
    """
    bars = state.get("bars") or []
    if not bars:
        return {"features_text": ""}
    try:
        from pa_features import from_bars, render_all_features

        code = _get_stock_code(state)
        frame = from_bars(bars, symbol=code, timeframe="1d")
        text = render_all_features(frame)
        return {"features_text": text}
    except Exception as exc:
        logger.warning("pa_features 特征渲染失败: %s", exc)
        return {"features_text": ""}


def stage1_node(state: InvestmentState) -> dict:
    """Stage1 市场诊断（LLM）：程序结构特征 + K 线摘要 → MarketDiagnosis JSON。

    组装 system_prompt（人设 + 市场诊断框架 + 输出要求），user 消息为
    结构特征文本与 K 线关键子集；解析失败时兜底返回空诊断，不阻塞 Stage2。
    """
    code = _get_stock_code(state)
    name = _get_stock_name(state)
    _stream_stage_event("diagnosis", "started", stock_code=code, stock_name=name)

    features_text = state.get("features_text", "") or ""
    market_data = state.get("market_data") or {}
    kline_subset = _kline_subset_json(market_data)

    # system_prompt：人设与思维方式 + 市场诊断框架（stage1 参考 prompt） + 输出要求
    persona = _load_txt("提示词大纲_人设与思维方式.txt")
    framework = _load_txt("市场诊断框架.txt")
    system_prompt = (
        f"{persona}\n\n{framework}\n\n"
        "你是 A 股市场诊断专家。基于下方程序计算的结构特征（客观锚点）与 K 线摘要，\n"
        "先诊断市场当前状态，再输出 MarketDiagnosis JSON（字段：cycle_position / direction /\n"
        "market_phase / diagnosis_confidence / detected_patterns / key_signals /\n"
        "support_levels / resistance_levels / risk_warning）。不要输出任何其他内容。"
    )
    user_content = f"{features_text}\n\n## K线摘要\n{kline_subset}"

    failed = False
    try:
        response = get_llm().invoke([
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_content),
        ])
        text = response.content if hasattr(response, "content") else str(response)
        parsed = json.loads(_strip_code_fence(text))
        diagnosis = MarketDiagnosis.model_validate(_coerce_diagnosis_json(parsed))
    except Exception as exc:
        logger.warning("Stage1 市场诊断解析失败: %s", exc)
        diagnosis = MarketDiagnosis()
        failed = True

    _stream_stage_event(
        "diagnosis", "done",
        stock_code=code,
        cycle_position=diagnosis.cycle_position,
        direction=diagnosis.direction,
    )
    # 解析失败 → 返回空诊断，令策略路由回退算法基线；
    # 与「LLM 明确输出 unknown」区分（后者按文档不加载策略、阶段二输出 wait）。
    return {"stage1_diagnosis": {} if failed else diagnosis.model_dump()}


def load_strategies_node(state: InvestmentState) -> dict:
    """加载策略文本：按《市场诊断框架》静态路由表（见 pa_strategy_router）选文件。

    路由依据阶段一诊断的 ``cycle_position`` / ``direction`` / ``spike_stage`` /
    ``alternative_cycle_position`` / ``detected_patterns`` / ``climax_risk``，并叠加
    窄通道、极速、A 股关键词等算法补充。诊断缺失时回退算法基线路由；
    ``cycle_position=unknown`` 时按文档不加载任何策略文件（阶段二输出 wait）。
    """
    diagnosis = state.get("stage1_diagnosis") or {}
    files = route_strategy_files(diagnosis, state.get("market_data") or {})
    if files:
        logger.info("策略路由：%d 个文件 %s", len(files), describe_files(files))
    else:
        logger.info("策略路由：无文件（诊断 unknown 或数据不足）")
    texts = [_load_txt(f) for f in files]
    return {"strategy_text": "\n\n---\n\n".join(texts)}


def inject_experience_node(state: InvestmentState) -> dict:
    """经验注入：从经验库检索相似历史案例写入 ``experience_refs``。

    读侧经验闭环——把系统复盘验证过的历史案例（含 MISS 失败反例）注入
    PA 分析上下文。任何失败仅告警并置空串，绝不阻塞主流程。
    """
    # 回测模式：历史时点之后积累的经验属于未来信息，禁用注入
    if state.get("backtest_mode"):
        return {"experience_refs": ""}

    from middleware.experience_injection import inject_experience

    try:
        code = _get_stock_code(state)
        name = _get_stock_name(state)
        market_data = state.get("market_data") or {}

        # user_intent：优先复用用户原始输入（parse_node 未落库原始字段时
        # 从 messages 提取；提取不到则空串）
        user_intent = _extract_user_input(state)

        # 结构信息（cycle_hint / channel_type）并入语义检索文本——
        # 不把 cycle_hint 作为结构化 market_cycle 硬 filter（不强依赖，
        # 避免 filter 过严导致检索为空），只增强 query_text 的语义相关性
        structure = market_data.get("structure") or {}
        context_hint = " ".join(
            x for x in [
                structure.get("cycle_hint", "") or "",
                structure.get("channel_type", "") or "",
            ] if x
        )
        if context_hint:
            user_intent = (
                f"{user_intent} {context_hint}".strip()
                if user_intent else context_hint
            )

        entities = {
            "stock_code": code,
            "stock_name": name,
        }

        ctx = inject_experience(entities, None, user_intent=user_intent)
        experience_refs = ctx.get("experience_refs", "") or ""
        if experience_refs:
            logger.info(
                "Experience injection: %d chars for %s %s",
                len(experience_refs), code, name,
            )
        return {"experience_refs": experience_refs}
    except Exception as exc:
        logger.warning("Experience injection failed: %s", exc)
        return {"experience_refs": ""}


def pa_node(state: InvestmentState) -> dict:
    """Stage2 交易决策（LLM）：Stage1 诊断 + 结构特征 + 策略 + 经验 → TechnicalResult。

    替换原单次分析：输入 = stage1_diagnosis + features_text + strategy_text +
    experience_refs + va_summary，输出含 order_type/entry_price 等扩展字段。
    """
    from agents.pa_agent import PA_SUBAGENT

    code = _get_stock_code(state)
    name = _get_stock_name(state)
    _stream_stage_event("technical", "started", stock_code=code, stock_name=name)

    # PA_SUBAGENT 基础 system_prompt + 两阶段编排（Stage2 交易决策）说明
    pa_prompt = PA_SUBAGENT["system_prompt"]
    stage2_prompt = (
        f"{pa_prompt}\n\n"
        "## 两阶段编排（Stage2 交易决策）\n"
        "你已获得 Stage1 市场诊断结果。请结合市场诊断、程序结构特征、交易策略库与\n"
        "历史经验，输出最终交易决策 TechnicalResult JSON（含 direction/confidence/\n"
        "market_cycle/patterns/support/resistance/signals/summary/risk_warnings，以及\n"
        "order_type/entry_price/take_profit_price/stop_loss_price/invalidation_price/\n"
        "estimated_win_rate/key_factors/watch_points）。不下单时 order_type=\"不下单\"\n"
        "且价格字段为 null。"
    )
    strategy = state.get("strategy_text", "")
    experience_refs = state.get("experience_refs", "") or ""
    stage1_diagnosis = state.get("stage1_diagnosis") or {}
    features_text = state.get("features_text", "") or ""
    kline_subset = _kline_subset_json(state.get("market_data") or {})

    # 历史经验参考小节（读侧经验注入）：仅在有注入内容时拼接
    exp_section = ""
    if experience_refs:
        exp_section = (
            "## 历史经验参考\n\n"
            "以下为系统复盘验证过的相似历史案例，供参考；失败反例请谨慎对待。\n\n"
            f"{experience_refs}\n\n"
        )

    gating = decision_gating_note(stage1_diagnosis)
    full_prompt = (
        f"{stage2_prompt}\n\n"
        f"## 市场诊断（Stage1）\n{json.dumps(stage1_diagnosis, ensure_ascii=False, default=str)}\n\n"
        f"{gating}"
        f"## 程序结构特征\n{features_text}\n\n"
        f"## 策略参考\n\n{strategy}\n\n"
        f"{exp_section}"
        f"## K线摘要\n{kline_subset}\n\n"
        "请输出 TechnicalResult JSON（含新字段），不要输出任何其他内容。\n"
        "格式注意：support/resistance 为单个数字或 null；signals 为字符串数组；"
        "必须包含 stock_code 与 stock_name（用题目给定的代码与名称）。"
    )

    response = get_llm().invoke([
        SystemMessage(content=full_prompt),
        HumanMessage(content=f"分析 {code} {name} 的技术面"),
    ])

    try:
        text = response.content if hasattr(response, "content") else str(response)
        parsed = json.loads(_strip_code_fence(text))
        pa = TechnicalResult.model_validate(_coerce_technical_json(parsed, state))
        _stream_stage_event("technical", "done", stock_code=code, direction=pa.direction)
        return {"pa_result": pa.model_dump()}
    except Exception as e:
        logger.warning("PA JSON parse failed: %s", e)
        _stream_stage_event("technical", "done", stock_code=code)
        return {"structured_response": {"error": True, "error_message": "技术分析结果无效，未生成决策"}}


def _save_decision_card(state: InvestmentState) -> None:
    """将技术分析结果写入 decision_cards 表（全量决策事实层）。

    估值摘要取自 state["va_summary"]（由主 Agent 两阶段编排传入）。
    供后续复盘与经验提升使用；任何失败仅记录 warning，绝不向上抛异常。
    """
    from sqlalchemy.dialects.mysql import insert as mysql_insert
    from sqlalchemy.orm import Session

    from shared.config import _engine
    from shared.models import DecisionCard

    try:
        stock_code = state.get("stock_code", "") or ""
        stock_name = state.get("stock_name", "") or ""
        va_summary = state.get("va_summary") or {}
        pa_result = state.get("pa_result")
        market_data = state.get("market_data") or {}
        # 幂等键：优先用 parse_node 生成的稳定 trace_id，缺省才兜底生成
        trace_id = state.get("trace_id", "") or generate_trace_id()

        # action 映射：direction → buy→BUY / sell→SELL / 其他→HOLD
        action = "HOLD"
        if pa_result:
            direction = (pa_result or {}).get("direction", "")
            action = {"buy": "BUY", "sell": "SELL"}.get(direction, "HOLD")

        current_price = market_data.get("last_close")

        # 行业分类（DB 查询，异常或缺失填空字符串）
        sector = ""
        try:
            from services.research_data import ResearchData

            industry = ResearchData(stock_code).industry(refresh=False) or {}
            sector = industry.get("industryL1", "") or ""
        except Exception as exc:
            logger.warning("获取行业分类失败: %s", exc)

        market_cycle = (pa_result or {}).get("market_cycle", "") or ""
        patterns = (pa_result or {}).get("patterns") or [""]
        pattern = patterns[0] if patterns else ""

        # reasoning：估值摘要 + 技术分析摘要，用 "；" 分隔，缺则留空
        reasoning = ""
        parts = []
        if va_summary.get("summary"):
            parts.append(str(va_summary["summary"]))
        if pa_result and pa_result.get("summary"):
            parts.append(str(pa_result["summary"]))
        reasoning = "；".join(parts)

        # data_sources：数据源清单 + 估值/技术原始结果
        data_sources = {
            "sources": ["kline", "financial", "llm_valuation", "llm_technical"],
            "valuation": va_summary,
            "technical": pa_result,
        }

        session = Session(_engine)
        try:
            # 幂等 upsert：同 trace_id 重复执行收敛到同一行，不覆盖已有内容
            stmt = mysql_insert(DecisionCard).values(
                trace_id=trace_id,
                agent_id=settings.INVESTMENT_AGENT_ID,
                symbol=stock_code,
                stock_name=stock_name,
                action=action,
                current_price=current_price,
                stop_loss_price=(pa_result or {}).get("support"),
                take_profit_price=(pa_result or {}).get("resistance"),
                reasoning=reasoning,
                data_sources=data_sources,
                status="PENDING",
                market_cycle=market_cycle,
                sector=sector,
                pattern=pattern,
            ).on_duplicate_key_update(id=DecisionCard.id)
            session.execute(stmt)
            session.commit()
        finally:
            session.close()
    except Exception as exc:
        logger.warning("写入决策卡片失败: %s", exc)


def merge_node(state: InvestmentState) -> dict:
    """合并结果，设置 structured_response 返回主 Agent。"""
    stock_code = _get_stock_code(state)
    stock_name = _get_stock_name(state)
    pa = state.get("pa_result") or {}

    # 构建技术分析结果（结构化输出 schema）
    result = TechnicalResult(
        stock_code=stock_code,
        stock_name=stock_name,
        direction=pa.get("direction", "neutral"),
        confidence=pa.get("confidence", 0.0),
        market_cycle=pa.get("market_cycle", ""),
        patterns=pa.get("patterns", []),
        support=pa.get("support"),
        resistance=pa.get("resistance"),
        signals=pa.get("signals", []),
        summary=pa.get("summary", ""),
        risk_warnings=pa.get("risk_warnings", []),
        trace_id=state.get("trace_id", ""),
        # Stage2 决策扩展字段（默认值向后兼容）
        order_type=pa.get("order_type", "不下单"),
        entry_price=pa.get("entry_price"),
        invalidation_price=pa.get("invalidation_price"),
        estimated_win_rate=pa.get("estimated_win_rate"),
        key_factors=pa.get("key_factors", []),
        watch_points=pa.get("watch_points", []),
    )

    if not state.get("backtest_mode"):
        _save_decision_card(state)

    # 完整结构化结果：TechnicalResult 基础上追加估值摘要/技术原始结果/融合决策，
    # 供主 Agent 汇总与 chat_service 组装前端决策卡片（value_assessment/pa_analysis/fusion）
    va_summary = state.get("va_summary") or {}
    pa_result = state.get("pa_result") or {}
    payload = result.model_dump()
    payload["va_summary"] = va_summary
    payload["pa_result"] = pa_result
    payload["fusion"] = _build_fusion(va_summary, pa_result)

    return {
        "messages": [AIMessage(content=f"{stock_code} {stock_name} 技术分析完成")],
        "structured_response": payload,
    }


def _build_fusion(va_summary: dict, pa_result: dict) -> dict:
    """组合估值摘要与技术分析结果，生成前端决策卡片的 fusion 字段。

    decision 与前端 DecisionCard 的 DECISION_STYLE key 对齐：
      不关注 / 买入 / 轻仓试水 / 等买点 / 减仓/警惕
    summary 拼接估值摘要 + 技术分析摘要（"；" 分隔，缺则留空）。
    """
    score = va_summary.get("final_score")
    if score is None:
        score = va_summary.get("score")
    try:
        score_f = float(score) if score is not None else None
    except (TypeError, ValueError):
        score_f = None
    blocked = bool(va_summary.get("blocked"))
    direction = (pa_result or {}).get("direction", "neutral")

    if blocked or (score_f is not None and score_f < 40):
        decision = "不关注"
    elif direction == "buy":
        decision = "买入" if (score_f is not None and score_f >= 60) else "轻仓试水"
    elif direction == "sell":
        decision = "减仓/警惕"
    else:
        decision = "等买点"

    parts: list[str] = []
    if va_summary.get("summary"):
        parts.append(str(va_summary["summary"]))
    if (pa_result or {}).get("summary"):
        parts.append(str(pa_result["summary"]))
    return {"decision": decision, "summary": "；".join(parts)}


# ── 构建 CompiledSubAgent ─────────────────────────────────────────────────────


def build_technical_analysis_agent() -> CompiledSubAgent:
    """构建并返回技术分析的 CompiledSubAgent。"""
    # Graph 定义（Pa_Agent 两阶段编排：市场诊断 → 交易决策）
    builder = StateGraph(InvestmentState)  # type: ignore

    builder.add_node("parse", parse_node)  # type: ignore
    builder.add_node("features", features_node)  # type: ignore
    builder.add_node("stage1", stage1_node)  # type: ignore
    builder.add_node("load_strategies", load_strategies_node)  # type: ignore
    builder.add_node("inject_experience", inject_experience_node)  # type: ignore
    builder.add_node("pa", pa_node)  # type: ignore  # stage2 决策
    builder.add_node("merge", merge_node)  # type: ignore

    builder.set_entry_point("parse")
    builder.add_conditional_edges(
        "parse", lambda state: "features" if state.get("bars") else END,
        {"features": "features", END: END},
    )
    builder.add_edge("features", "stage1")
    builder.add_edge("stage1", "load_strategies")
    builder.add_edge("load_strategies", "inject_experience")
    builder.add_edge("inject_experience", "pa")
    builder.add_conditional_edges(
        "pa", lambda state: "merge" if state.get("pa_result") else END,
        {"merge": "merge", END: END},
    )
    builder.add_edge("merge", END)

    graph = builder.compile()

    logger.info("Technical analysis CompiledSubAgent built")

    return CompiledSubAgent(
        name="technical_analysis",
        description="A 股技术分析：对指定股票做技术面分析，输出方向判断",
        runnable=graph,
    )
