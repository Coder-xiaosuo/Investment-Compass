"""Direction scoring. The legacy profit_ratio is the underlying asset return."""
from datetime import date


def evaluate_signal(action: str, current_price: float, future_bars: list[dict], horizon: int) -> dict:
    """决策验证，口径与 scripts/review_decisions.py 完全一致。

    - 后续行情不足 horizon 根 → evaluated=False。
    - close_10 取最后一根（第 horizon 根）收盘价；high/low 取区间极值。
    - BUY 需 10 日后收盘上涨为 HIT，SELL 需下跌为 HIT。
    - actual_trend：|profit_ratio| < 1% → 震荡；>0 → 上涨；否则下跌。
    """
    if action not in ("BUY", "SELL") or current_price <= 0 or horizon <= 0:
        return {"evaluated": False, "reason": "无有效方向或价格窗口"}
    if len(future_bars) < horizon:
        return {"evaluated": False, "reason": "后续行情不足"}

    future_bars = future_bars[:horizon]
    close_10 = float(future_bars[-1]["close"])
    high_max = max(float(b["high"]) for b in future_bars)
    low_min = min(float(b["low"]) for b in future_bars)

    profit_ratio = round(close_10 / current_price - 1, 4)
    high_ratio = round(high_max / current_price - 1, 4)
    low_ratio = round(low_min / current_price - 1, 4)

    if action == "BUY":
        verdict = "HIT" if close_10 > current_price else "MISS"
    else:  # SELL
        verdict = "HIT" if close_10 < current_price else "MISS"

    if abs(profit_ratio) < 0.01:
        actual_trend = "震荡"
    elif profit_ratio > 0:
        actual_trend = "上涨"
    else:
        actual_trend = "下跌"

    return {
        "evaluated": True,
        "verdict": verdict,
        "profit_ratio": profit_ratio,
        "high_ratio": high_ratio,
        "low_ratio": low_ratio,
        "actual_trend": actual_trend,
        "close_10": close_10,
    }


def summarize_signals(decisions: list[dict], dates: list[date], sampled: list[date]) -> dict:
    """从 decisions 汇总统计。

    decisions 条目统一结构（含 skipped / valuation_missing / evaluated /
    verdict / profit_ratio / high_ratio / low_ratio）。
    """
    total_analyzed = sum(1 for d in decisions if not d.get("skipped"))
    skipped_history = sum(1 for d in decisions if d.get("skipped"))
    valuation_missing_points = sum(1 for d in decisions if d.get("valuation_missing"))

    action_dist = {"BUY": 0, "SELL": 0, "HOLD": 0}
    for dec in decisions:
        if dec["action"] in action_dist:
            action_dist[dec["action"]] += 1

    evaluated_entries = [dec for dec in decisions if dec.get("evaluated")]
    evaluated_count = len(evaluated_entries)
    hit_count = sum(1 for dec in evaluated_entries if dec.get("verdict") == "HIT")

    def _avg(entries: list[dict], key: str) -> float | None:
        vals = [dec.get(key) for dec in entries if dec.get(key) is not None]
        if not vals:
            return None
        return round(sum(vals) / len(vals), 4)

    per_action_stats: dict[str, dict] = {}
    for act in ("BUY", "SELL", "HOLD"):
        group = [dec for dec in decisions if dec.get("action") == act]
        ev_group = [dec for dec in group if dec.get("evaluated")]
        per_action_stats[act] = {
            "count": len(group),
            "hit_rate": (
                round(sum(1 for dec in ev_group if dec.get("verdict") == "HIT") / len(ev_group), 4)
                if ev_group else None
            ),
            "avg_profit_ratio": _avg(ev_group, "profit_ratio"),
        }

    highs = [dec.get("high_ratio") for dec in evaluated_entries if dec.get("high_ratio") is not None]
    lows = [dec.get("low_ratio") for dec in evaluated_entries if dec.get("low_ratio") is not None]

    return {
        "total_analyzed": total_analyzed,
        "skipped_history": skipped_history,
        "total_trading_days": len(dates),
        "sample_count": len(sampled),
        "action_dist": action_dist,
        "evaluated_count": evaluated_count,
        "hit_count": hit_count,
        "hit_rate": round(hit_count / evaluated_count, 4) if evaluated_count else None,
        "avg_profit_ratio": _avg(evaluated_entries, "profit_ratio"),
        "avg_high_ratio": round(sum(highs) / len(highs), 4) if highs else None,
        "avg_low_ratio": round(sum(lows) / len(lows), 4) if lows else None,
        "verdict_count": {"HIT": hit_count, "MISS": evaluated_count - hit_count},
        "per_action_stats": per_action_stats,
        "valuation_missing_rate": (
            round(valuation_missing_points / total_analyzed, 4) if total_analyzed else None
        ),
    }
