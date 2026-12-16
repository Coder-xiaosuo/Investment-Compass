"""
基于规则的价值估值评分引擎。

对个股的财务数据进行多维度打分，输出综合价值评分和等级。
"""

import logging
from typing import Optional
from domain.market import finite_number

logger = logging.getLogger(__name__)

# ── 维度权重（基础） ──────────────────────────────────────────────
PROFIT_WEIGHT = 0.30       # 盈利能力
GROWTH_WEIGHT = 0.25       # 成长性
VAL_WEIGHT = 0.20          # 估值
HEALTH_WEIGHT = 0.15       # 财务健康
QUALITY_WEIGHT = 0.10      # 收益质量

# ── 行业调整映射 ──────────────────────────────────────────────────
# 格式: (profit_adj, growth_adj, val_adj, health_adj, quality_adj)
INDUSTRY_ADJUSTMENTS = {
    "消费":    (0.05, -0.05, 0.00, 0.00, 0.00),
    "医药":    (0.05, -0.05, 0.00, 0.00, 0.00),
    "科技":    (-0.05, 0.10, 0.00, 0.00, 0.00),
    "金融":    (0.05, -0.10, 0.00, 0.05, 0.00),
    "周期":    (0.00, -0.05, 0.10, 0.00, 0.00),
}

# ── 等级阈值 ──────────────────────────────────────────────────
LEVEL_THRESHOLDS = [
    (80, "优质"),
    (60, "良好"),
    (40, "一般"),
]


def _score_roe(roe: Optional[float]) -> tuple:
    """ROE 评分。
    
    <5% → 0分, 5-10% → 40分, 10-15% → 60分, 15-20% → 80分, >20% → 100分
    """
    v = finite_number(roe)
    if v is None:
        return None, "ROE 数据缺失，未计分"
    if v < 5:
        return 0, f"ROE={v:.1f}% < 5%，得 0 分"
    if v < 10:
        return 40, f"ROE={v:.1f}% 在 5-10% 区间，得 40 分"
    if v < 15:
        return 60, f"ROE={v:.1f}% 在 10-15% 区间，得 60 分"
    if v < 20:
        return 80, f"ROE={v:.1f}% 在 15-20% 区间，得 80 分"
    return 100, f"ROE={v:.1f}% > 20%，得 100 分"


def _score_gross_margin(margin: Optional[float]) -> tuple:
    """毛利率评分。
    
    <20% → 0分, 20-40% → 40分, 40-60% → 70分, 60-80% → 85分, >80% → 100分
    """
    v = finite_number(margin)
    if v is None:
        return None, "毛利率数据缺失，未计分"
    if v < 20:
        return 0, f"毛利率={v:.1f}% < 20%，得 0 分"
    if v < 40:
        return 40, f"毛利率={v:.1f}% 在 20-40% 区间，得 40 分"
    if v < 60:
        return 70, f"毛利率={v:.1f}% 在 40-60% 区间，得 70 分"
    if v < 80:
        return 85, f"毛利率={v:.1f}% 在 60-80% 区间，得 85 分"
    return 100, f"毛利率={v:.1f}% > 80%，得 100 分"


def _score_net_margin(margin: Optional[float]) -> tuple:
    """净利率评分。
    
    <5% → 0分, 5-10% → 40分, 10-20% → 70分, >20% → 90分
    """
    v = finite_number(margin)
    if v is None:
        return None, "净利率数据缺失，未计分"
    if v < 5:
        return 0, f"净利率={v:.1f}% < 5%，得 0 分"
    if v < 10:
        return 40, f"净利率={v:.1f}% 在 5-10% 区间，得 40 分"
    if v < 20:
        return 70, f"净利率={v:.1f}% 在 10-20% 区间，得 70 分"
    return 90, f"净利率={v:.1f}% > 20%，得 90 分"


def _score_revenue_growth(growth: Optional[float]) -> tuple:
    """营收增速评分。
    
    <0% → 0分, 0-10% → 40分, 10-20% → 70分, 20-30% → 85分, >30% → 100分
    """
    v = finite_number(growth)
    if v is None:
        return None, "营收增速数据缺失，未计分"
    if v < 0:
        return 0, f"营收增速={v:.1f}% 为负，得 0 分"
    if v < 10:
        return 40, f"营收增速={v:.1f}% 在 0-10% 区间，得 40 分"
    if v < 20:
        return 70, f"营收增速={v:.1f}% 在 10-20% 区间，得 70 分"
    if v < 30:
        return 85, f"营收增速={v:.1f}% 在 20-30% 区间，得 85 分"
    return 100, f"营收增速={v:.1f}% > 30%，得 100 分"


def _score_profit_growth(growth: Optional[float]) -> tuple:
    """利润增速评分。
    
    <0% → 0分, 0-10% → 40分, 10-20% → 70分, 20-30% → 85分, >30% → 100分
    """
    v = finite_number(growth)
    if v is None:
        return None, "利润增速数据缺失，未计分"
    if v < 0:
        return 0, f"利润增速={v:.1f}% 为负，得 0 分"
    if v < 10:
        return 40, f"利润增速={v:.1f}% 在 0-10% 区间，得 40 分"
    if v < 20:
        return 70, f"利润增速={v:.1f}% 在 10-20% 区间，得 70 分"
    if v < 30:
        return 85, f"利润增速={v:.1f}% 在 20-30% 区间，得 85 分"
    return 100, f"利润增速={v:.1f}% > 30%，得 100 分"


def _score_pe(pe: Optional[float]) -> tuple:
    """PE 评分（越低越好）。
    
    >50 → 10分, 30-50 → 30分, 15-30 → 60分, 10-15 → 80分, <10 → 90分
    """
    v = finite_number(pe)
    if v is None:
        return None, "PE 数据缺失"  # None 表示缺失，外部处理
    if v <= 0:
        return None, "滚动市盈率非正，未计分"
    if v > 50:
        return 10, f"PE={v:.1f} > 50，估值较高，得 10 分"
    if v > 30:
        return 30, f"PE={v:.1f} 在 30-50 区间，得 30 分"
    if v > 15:
        return 60, f"PE={v:.1f} 在 15-30 区间，得 60 分"
    if v > 10:
        return 80, f"PE={v:.1f} 在 10-15 区间，得 80 分"
    return 90, f"PE={v:.1f} < 10，估值较低，得 90 分"


def _score_pb(pb: Optional[float]) -> tuple:
    """PB 评分（越低越好）。
    
    >10 → 10分, 5-10 → 30分, 3-5 → 50分, 1-3 → 80分, <1 → 90分
    """
    v = finite_number(pb)
    if v is None:
        return None, "PB 数据缺失"  # None 表示缺失，外部处理
    if v <= 0:
        return None, "市净率非正，未计分"
    if v > 10:
        return 10, f"PB={v:.1f} > 10，估值较高，得 10 分"
    if v > 5:
        return 30, f"PB={v:.1f} 在 5-10 区间，得 30 分"
    if v > 3:
        return 50, f"PB={v:.1f} 在 3-5 区间，得 50 分"
    if v > 1:
        return 80, f"PB={v:.1f} 在 1-3 区间，得 80 分"
    return 90, f"PB={v:.1f} < 1，估值较低，得 90 分"


def _score_debt_ratio(ratio: Optional[float]) -> tuple:
    """资产负债率评分。
    
    <30% → 90分, 30-50% → 70分, 50-70% → 40分, >70% → 10分
    """
    v = finite_number(ratio)
    if v is None:
        return None, "资产负债率数据缺失，未计分"
    if v < 30:
        return 90, f"资产负债率={v:.1f}% < 30%，负债水平低，得 90 分"
    if v < 50:
        return 70, f"资产负债率={v:.1f}% 在 30-50% 区间，得 70 分"
    if v < 70:
        return 40, f"资产负债率={v:.1f}% 在 50-70% 区间，得 40 分"
    return 10, f"资产负债率={v:.1f}% > 70%，负债水平高，得 10 分"


def _score_current_ratio(ratio: Optional[float]) -> tuple:
    """流动比率评分。
    
    >2.0 → 90分, 1.5-2.0 → 70分, 1.0-1.5 → 40分, <1.0 → 10分
    """
    v = finite_number(ratio)
    if v is None:
        return None, "流动比率数据缺失，未计分"
    if v > 2.0:
        return 90, f"流动比率={v:.2f} > 2.0，流动性好，得 90 分"
    if v > 1.5:
        return 70, f"流动比率={v:.2f} 在 1.5-2.0 区间，得 70 分"
    if v > 1.0:
        return 40, f"流动比率={v:.2f} 在 1.0-1.5 区间，得 40 分"
    return 10, f"流动比率={v:.2f} < 1.0，流动性差，得 10 分"


def _score_cash_ratio(ratio: Optional[float]) -> tuple:
    """经营现金流/净利润评分。
    
    >1.0 → 90分, 0.5-1.0 → 60分, <0.5 → 20分
    """
    v = finite_number(ratio)
    if v is None:
        return None, "经营现金流/净利润数据缺失，未计分"
    if v > 1.0:
        return 90, f"现金流/净利润={v:.2f} > 1.0，收益质量高，得 90 分"
    if v > 0.5:
        return 60, f"现金流/净利润={v:.2f} 在 0.5-1.0 区间，得 60 分"
    return 20, f"现金流/净利润={v:.2f} < 0.5，收益质量低，得 20 分"


def _dimension(*parts) -> dict:
    """Normalize weights over observed inputs, keeping missing metrics visible."""
    valid = [(score, weight) for (score, _), weight in parts if score is not None]
    total = sum(weight for _, weight in valid)
    return {
        "score": round(sum(score * weight for score, weight in valid) / total, 2) if total else None,
        "details": [detail for (_, detail), _ in parts],
    }


def _get_industry_adjustment(industry: Optional[str]) -> dict:
    """根据行业获取权重调整量。
    
    Args:
        industry: 行业（L1 分类）
        
    Returns:
        包含各维度调整量的 dict
    """
    if not industry:
        return {}

    # 模糊匹配：检查行业名是否包含调整表中任意key
    for key, (p_adj, g_adj, v_adj, h_adj, q_adj) in INDUSTRY_ADJUSTMENTS.items():
        if key in industry:
            logger.info("行业 '%s' 匹配调整规则 '%s'", industry, key)
            return {
                "profit_adj": p_adj,
                "growth_adj": g_adj,
                "val_adj": v_adj,
                "health_adj": h_adj,
                "quality_adj": q_adj,
            }

    return {}


def _get_level(total_score: float) -> str:
    """根据总分确定等级。"""
    for threshold, level in LEVEL_THRESHOLDS:
        if total_score >= threshold:
            return level
    return "差"


def score(financial_data: dict, industry: str = None) -> dict:
    """
    Score a stock based on its financial data.
    
    Args:
        financial_data: dict with financial metrics, expected to contain:
            - roe: float (ROE percentage)
            - gross_margin: float (毛利率 percentage)
            - net_margin: float (净利率 percentage)
            - revenue_growth: float (营收增速 percentage)
            - profit_growth: float (利润增速 percentage)
            - debt_ratio: float (资产负债率 percentage)
            - current_ratio: float (流动比率, dimensionless)
            - cash_ratio: float (经营现金流/净利润 ratio, dimensionless)
            - pe_ttm: float (PE TTM, from valuation)
            - pb: float (PB, from valuation)
            - report_date: str (latest report date, optional)
        industry: Industry classification (L1), e.g. "食品饮料", "银行", "科技"
            
    Returns:
        dict with:
            - total_score: float (0-100)
            - level: str ("优质" / "良好" / "一般" / "差")
            - dimensions: dict with sub-scores
            - details: list of str explanations
    """
    logger.info("开始评分，行业=%s", industry)

    adj = _get_industry_adjustment(industry)
    data = financial_data
    parts = {
        "盈利能力": (_dimension((_score_roe(data.get("roe")), 4),
                            (_score_gross_margin(data.get("gross_margin")), 3),
                            (_score_net_margin(data.get("net_margin")), 3)), PROFIT_WEIGHT + adj.get("profit_adj", 0)),
        "成长性": (_dimension((_score_revenue_growth(data.get("revenue_growth")), 1),
                           (_score_profit_growth(data.get("profit_growth")), 1)), GROWTH_WEIGHT + adj.get("growth_adj", 0)),
        "估值": (_dimension((_score_pe(data.get("pe_ttm")), 1),
                          (_score_pb(data.get("pb")), 1)), VAL_WEIGHT + adj.get("val_adj", 0)),
        "财务健康": (_dimension((_score_debt_ratio(data.get("debt_ratio")), 6),
                            (_score_current_ratio(data.get("current_ratio")), 4)), HEALTH_WEIGHT + adj.get("health_adj", 0)),
        "收益质量": (_dimension((_score_cash_ratio(data.get("cash_ratio")), 1)), QUALITY_WEIGHT + adj.get("quality_adj", 0)),
    }
    valid = [(part["score"], weight) for part, weight in parts.values() if part["score"] is not None]
    total = sum(weight for _, weight in valid)
    if not total:
        return {}
    total_score = round(sum(value * weight for value, weight in valid) / total, 2)
    level = _get_level(total_score)
    dimensions = {
        name: {"score": part["score"], "weight": round(weight * 100 / total, 1) if part["score"] is not None else 0}
        for name, (part, weight) in parts.items()
    }
    details = [detail for part, _ in parts.values() for detail in part["details"]]

    if adj:
        details.append(f"行业'{industry}'触发调整：{adj}")

    result = {
        "total_score": total_score,
        "level": level,
        "dimensions": dimensions,
        "details": details,
    }

    logger.info("评分完成：总分=%.2f，等级=%s", total_score, level)
    return result
