"""PA 策略静态路由 + skill 索引。

背景
----
《市场诊断框架》「诊断输出格式」章节（`pa_analyzer/prompts/市场诊断框架.txt`
第 1393–1486 行）已给出一张**完整的静态路由表**：由阶段一诊断输出的
``cycle_position`` / ``spike_stage`` / ``alternative_cycle_position`` /
``detected_patterns`` / ``climax_risk`` 决定阶段二加载哪些策略文件。
本模块把该表落成代码，取代原先只依赖算法字段（``channel_type`` /
``atr_pct`` / ``hl_trend_pct``）的粗粒度路由。

两类职责
--------
1. ``route_strategy_files()``：确定性路由（主路径，见文档表格）。
2. ``load_skills()`` / ``skill_index_text()``：把 ``pa_analyzer/skills/*``
   的 ``name + description`` 解析成索引，作为路由目标的可读描述与（可选）
   LLM 辅助路由的输入。

设计约束
----------------------
- ``cycle_position == "unknown"`` → **不加载任何策略文件**，阶段二输出 wait。
- 路由结果不可被 LLM 覆盖（文档明确 ``strategy_files_needed`` 仅供参考）。
- 诊断缺失（阶段一解析失败）→ 回退算法基线路由，保证链路不中断。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_PA_DIR = Path(__file__).resolve().parent.parent / "pa_analyzer"
PROMPT_DIR = _PA_DIR / "prompts"
SKILLS_DIR = _PA_DIR / "skills"

# ── 状态 → 策略族（《市场诊断框架》§诊断输出格式） ─────────────────────────────

_CHANNEL_FILES: dict[str, tuple[str, str]] = {
    "bullish": ("上涨通道分析识别.txt", "上涨通道交易策略.txt"),
    "bearish": ("下跌通道分析识别.txt", "下跌通道交易策略.txt"),
}
_RANGE_FILES: tuple[str, str] = ("震荡区间分析识别.txt", "震荡区间交易策略.txt")
_SPIKE_FILES: dict[str, tuple[str, str]] = {
    "上涨": ("极速上涨分析识别.txt", "极速上涨交易策略.txt"),
    "下跌": ("极速下跌分析识别.txt", "极速下跌交易策略.txt"),
}

# cycle_position → 策略族（spike / micro_channel 归极速族；三个 TR 归震荡族）
_SPIKE_STATES = {"spike", "micro_channel"}
_CHANNEL_STATES = {"tight_channel", "normal_channel", "broad_channel"}
_RANGE_STATES = {"trending_tr", "trading_range", "extreme_tr"}

_SPIKE_STAGE_FILES = ("极速上涨分析识别.txt", "极速上涨交易策略.txt",
                      "极速下跌分析识别.txt", "极速下跌交易策略.txt")

# detected_patterns → 策略文件（文档第 1447–1466 行判定表）
PATTERN_TO_FILES: dict[str, list[str]] = {
    "wedge": ["文件14-楔形形态分析交易.txt"],
    "reversal_attempt": ["文件15-二次入场机会.txt", "文件25-主要趋势反转MTR.txt", "文件24-最终旗形与趋势末端.txt"],
    "mtr": ["文件15-二次入场机会.txt", "文件25-主要趋势反转MTR.txt", "文件24-最终旗形与趋势末端.txt"],
    "final_flag": ["文件15-二次入场机会.txt", "文件25-主要趋势反转MTR.txt", "文件24-最终旗形与趋势末端.txt"],
    "h1": ["文件19-H1H2-L1L2计数.txt"],
    "h2": ["文件19-H1H2-L1L2计数.txt"],
    "l1": ["文件19-H1H2-L1L2计数.txt"],
    "l2": ["文件19-H1H2-L1L2计数.txt"],
    "breakout_test": ["文件18-突破失败与突破测试.txt"],
    "breakout_pullback": ["文件18-突破失败与突破测试.txt"],
    "breakout_failure": ["文件18-突破失败与突破测试.txt", "文件22-信号失败后的磁力位.txt"],
    "failed_breakout": ["文件18-突破失败与突破测试.txt", "文件22-信号失败后的磁力位.txt"],
    "always_in": ["文件20-AlwaysIn与20GB.txt"],
    "ail": ["文件20-AlwaysIn与20GB.txt"],
    "ais": ["文件20-AlwaysIn与20GB.txt"],
    "20gb": ["文件20-AlwaysIn与20GB.txt"],
    "gap_bar": ["文件20-AlwaysIn与20GB.txt"],
    "opening_gap": ["文件20-AlwaysIn与20GB.txt"],
    "barbwire": ["文件21-铁丝网与无交易环境.txt"],
    "wire": ["文件21-铁丝网与无交易环境.txt"],
    "overlap": ["文件21-铁丝网与无交易环境.txt"],
    "middle_range": ["文件21-铁丝网与无交易环境.txt"],
    "failed_signal": ["文件22-信号失败后的磁力位.txt"],
    "magnet": ["文件22-信号失败后的磁力位.txt"],
    "trapped_traders": ["文件22-信号失败后的磁力位.txt"],
    "ascending_triangle": ["文件27-三角形与收敛形态.txt"],
    "descending_triangle": ["文件27-三角形与收敛形态.txt"],
    "symmetrical_triangle": ["文件27-三角形与收敛形态.txt"],
    "expanding_triangle": ["文件27-三角形与收敛形态.txt"],
    "double_top_bottom": ["文件28-双重顶底与微型结构.txt"],
    "limit_up_board": ["A股涨停板策略.txt"],
    "gap_breakout": ["A股缺口策略.txt"],
    "gap_exhaustion": ["A股缺口策略.txt"],
    "integer_level": ["A股支撑阻力.txt"],
    "chip_dense": ["A股支撑阻力.txt"],
    "sector_leader": ["A股板块联动.txt"],
}
# 尖峰/高潮类 pattern → 极速族（方向在运行时决定）
_SPIKE_PATTERNS = {
    "spike_candidate", "spike_active", "spike_ending", "spike_transitioning",
    "climax_warning", "climax_triggered",
}

# 阶段二常驻基础文件（逐棒 playbook / K线字典 / 止损止盈 / MeasuredMove）
BASE_STRATEGY_FILES = [
    "逐棒分析检查单.txt",
    "文件16-K线信号识别.txt",
    "文件17-止损和止盈与仓位管理.txt",
    "文件23-MeasuredMove与结构目标.txt",
]
# A 股专属（按算法信号关键词兜底匹配）
_A_SHARE_KEYWORD_FILES = {
    "涨停": "A股涨停板策略.txt",
    "缺口": "A股缺口策略.txt",
    "支撑阻力": "A股支撑阻力.txt",
    "板块联动": "A股板块联动.txt",
}


# ── skill 索引（name + description） ─────────────────────────────────────────

@dataclass(frozen=True)
class SkillSpec:
    """单个策略 skill：目录名、frontmatter 的 name/description、对应源 txt。"""

    skill_id: str
    name: str
    description: str
    source_file: str
    skill_dir: Path


_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_SOURCE_RE = re.compile(r"源文件：`prompts/([^`]+)`")


@lru_cache(maxsize=1)
def load_skills() -> dict[str, SkillSpec]:
    """扫描 ``pa_analyzer/skills/*/SKILL.md``，返回 ``{源txt文件名: SkillSpec}``。"""
    skills: dict[str, SkillSpec] = {}
    if not SKILLS_DIR.is_dir():
        logger.warning("skills 目录不存在：%s", SKILLS_DIR)
        return skills
    for skill_dir in sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir()):
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            continue
        text = skill_md.read_text(encoding="utf-8")
        block = _FRONTMATTER_RE.match(text)
        meta = block.group(1) if block else ""
        name = _frontmatter_value(meta, "name") or skill_dir.name
        description = _frontmatter_value(meta, "description")
        src = _SOURCE_RE.search(text)
        if not src:
            logger.warning("skill 缺少「源文件」声明：%s", skill_md)
            continue
        skills[src.group(1).strip()] = SkillSpec(
            skill_id=skill_dir.name, name=name, description=description,
            source_file=src.group(1).strip(), skill_dir=skill_dir,
        )
    return skills


def _frontmatter_value(meta: str, key: str) -> str:
    m = re.search(rf"^{key}:\s*(.+)$", meta, re.MULTILINE)
    return m.group(1).strip() if m else ""


def skill_index_text() -> str:
    """全部 skill 的 ``name: description`` 索引（用于 LLM 辅助路由，约 2–3k 字符）。"""
    skills = load_skills()
    lines = [f"- {s.name}: {s.description}" for s in skills.values()]
    return "\n".join(lines)


def describe_files(files: list[str]) -> list[str]:
    """把文件名列表映射为 skill 名（用于日志与可观测性）。"""
    skills = load_skills()
    out: list[str] = []
    for f in files:
        spec = skills.get(f)
        out.append(spec.name if spec else f)
    return out


# ── 静态路由 ────────────────────────────────────────────────────────────────

def _channel_family(cycle_position: str, direction: str) -> list[str]:
    """按状态 + 方向返回策略族文件（不含 detected_patterns 与基础文件）。"""
    d = direction if direction in _CHANNEL_FILES else "neutral"

    if cycle_position in _SPIKE_STATES:
        if d == "bullish":
            return list(_SPIKE_FILES["上涨"])
        if d == "bearish":
            return list(_SPIKE_FILES["下跌"])
        return list(_SPIKE_STAGE_FILES)  # 方向不明：两向都载

    if cycle_position in _CHANNEL_STATES:
        if d == "neutral":
            return list(_RANGE_FILES)  # 方向不明时按震荡族兜底
        return list(_CHANNEL_FILES[d])

    if cycle_position in _RANGE_STATES:
        return list(_RANGE_FILES)

    return []


def _spike_stage_family(spike_stage: str, direction: str) -> list[str]:
    """文档 spike_stage 路由（第 1426–1431 行）：仅 spike/micro_channel 时生效。"""
    spike = _channel_family("spike", direction)
    channel = _channel_family("tight_channel", direction)
    if spike_stage == "active":
        return spike
    if spike_stage == "ending":
        return spike + channel  # 预加载通道策略
    if spike_stage == "transitioning":
        return channel  # 已转通道，按通道态处理
    return []


def _files_for_patterns(patterns: list[str], direction: str) -> list[str]:
    files: list[str] = []
    for raw in patterns:
        key = str(raw).strip().lower()
        if key in PATTERN_TO_FILES:
            files.extend(PATTERN_TO_FILES[key])
        elif key in _SPIKE_PATTERNS:
            files.extend(_channel_family("spike", direction))
    return files


def baseline_route(market_data: dict[str, Any]) -> list[str]:
    """算法字段基线路由（阶段一诊断缺失时的回退，保持原 ``_route_strategy`` 行为）。"""
    files: list[str] = []

    channel = (market_data.get("structure") or {}).get("channel_type", "trading_range")
    files.extend({
        "bull_channel": _CHANNEL_FILES["bullish"],
        "bear_channel": _CHANNEL_FILES["bearish"],
    }.get(channel, _RANGE_FILES))

    if (market_data.get("volatility") or {}).get("atr_pct", 0) < 1.0:
        files.append("文件13-窄通道与宽通道策略.txt")

    hl_trend = (market_data.get("structure") or {}).get("hl_trend_pct", 0)
    if abs(hl_trend) > 8:
        direction = "上涨" if hl_trend > 0 else "下跌"
        files.extend(_SPIKE_FILES[direction])

    files.extend(BASE_STRATEGY_FILES)

    for keyword, fname in _A_SHARE_KEYWORD_FILES.items():
        if any(keyword in str(s) for s in (market_data.get("signals") or [])):
            files.append(fname)

    return _dedup(files)


def route_strategy_files(
    diagnosis: dict[str, Any] | None, market_data: dict[str, Any]
) -> list[str]:
    """按《市场诊断框架》静态路由表选择阶段二策略文件。

    - 诊断缺失（阶段一解析失败）→ 回退 :func:`baseline_route`（保证链路不中断）。
    - ``cycle_position == "unknown"`` → 返回空表（文档：阶段二输出 wait）。
    - 其余：策略族（状态+方向） ∪ spike_stage ∪ detected_patterns/climax_risk
      ∪ alternative_cycle_position ∪ 基础文件 ∪ 算法补充（窄通道/极速/A股关键词）。
    """
    diagnosis = diagnosis or {}
    cycle_position = str(diagnosis.get("cycle_position") or "").strip()

    # 诊断缺失 → 基线回退
    if not cycle_position:
        logger.info("阶段一诊断缺失，回退算法基线路由")
        return baseline_route(market_data)

    # 文档：数据不足/无法诊断 → 不加载任何策略文件
    if cycle_position == "unknown":
        logger.info("cycle_position=unknown：按文档不加载策略文件（阶段二应输出 wait）")
        return []

    direction = str(diagnosis.get("direction") or "neutral").strip()

    files: list[str] = []
    files.extend(_channel_family(cycle_position, direction))

    # spike_stage 细分（仅尖峰族）
    if cycle_position in _SPIKE_STATES:
        stage_files = _spike_stage_family(str(diagnosis.get("spike_stage") or ""), direction)
        files = stage_files or files

    # detected_patterns + climax_risk
    patterns = [str(p) for p in (diagnosis.get("detected_patterns") or [])]
    if str(diagnosis.get("climax_risk") or "") in ("warning", "triggered"):
        patterns.append("climax_triggered")
    files.extend(_files_for_patterns(patterns, direction))

    # alternative_cycle_position：同时加载备选状态策略（文档第 1433–1436 行）
    alt = str(diagnosis.get("alternative_cycle_position") or "").strip()
    if alt and alt != "unknown":
        files.extend(_channel_family(alt, direction))

    # 算法补充（保持原有确定性优势）
    if (market_data.get("volatility") or {}).get("atr_pct", 0) < 1.0:
        files.append("文件13-窄通道与宽通道策略.txt")
    hl_trend = (market_data.get("structure") or {}).get("hl_trend_pct", 0)
    if abs(hl_trend) > 8:
        direction_cn = "上涨" if hl_trend > 0 else "下跌"
        files.extend(_SPIKE_FILES[direction_cn])
    for keyword, fname in _A_SHARE_KEYWORD_FILES.items():
        if any(keyword in str(s) for s in (market_data.get("signals") or [])):
            files.append(fname)

    files.extend(BASE_STRATEGY_FILES)
    return _dedup(files)


def _dedup(files: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for f in files:
        if f and f not in seen:
            seen.add(f)
            out.append(f)
    return out


# ── 阶段二门槛提示（文档第 1424 / 1438–1441 行） ─────────────────────────────

def decision_gating_note(diagnosis: dict[str, Any] | None) -> str:
    """按诊断输出生成阶段二决策门槛提示；无需提示时返回空串。"""
    diagnosis = diagnosis or {}
    notes: list[str] = []

    if str(diagnosis.get("cycle_position") or "") == "unknown":
        notes.append("- 阶段一诊断为 unknown（数据不足）：必须 order_type=\"不下单\"，输出等待条件。")

    confidence = diagnosis.get("diagnosis_confidence")
    if isinstance(confidence, (int, float)) and confidence < 50:
        if not (diagnosis.get("key_signals") or []):
            notes.append("- 诊断置信度 <50 且无关键信号：强烈倾向不下单。")
        else:
            notes.append("- 诊断置信度 30–49：显著降低 trade_confidence。")

    if str(diagnosis.get("market_phase") or "") == "transitioning":
        risk = str(diagnosis.get("transition_risk") or "")
        if risk == "high":
            notes.append("- 状态转换（高风险）：提高门槛，优先等待二次入场/突破回踩/边界信号，弱信号直接不下单，目标更保守。")
        elif risk == "medium":
            notes.append("- 状态转换（中风险）：放弃弱信号与中间位置，只做结构清晰且失效位明确的方案。")

    if not notes:
        return ""
    return "## 阶段二决策门槛（由阶段一诊断派生，必须遵守）\n" + "\n".join(notes) + "\n\n"


# ── 单一事实源校验 ──────────────────────────────────────────────────────────

def verify_reference_sync() -> list[str]:
    """校验 ``skills/*/references/*.md`` 与 ``prompts/*.txt`` 正文是否一致。

    镜像 .md 比源 .txt 多一层 YAML frontmatter（``source`` / ``skill``），
    比对时先剥离；返回正文不一致的源文件名列表（空列表 = 一致）。
    """
    mismatched: list[str] = []
    for fname, spec in load_skills().items():
        ref_dir = spec.skill_dir / "references"
        txt = PROMPT_DIR / fname
        if not txt.exists() or not ref_dir.is_dir():
            mismatched.append(fname)
            continue
        refs = list(ref_dir.glob("*.md"))
        if len(refs) != 1:
            mismatched.append(fname)
            continue
        try:
            a = txt.read_text(encoding="utf-8").strip()
            raw = refs[0].read_text(encoding="utf-8")
        except OSError:
            mismatched.append(fname)
            continue
        block = _FRONTMATTER_RE.match(raw)
        b = (raw[block.end():] if block else raw).strip()
        if a != b:
            mismatched.append(fname)
    return mismatched
