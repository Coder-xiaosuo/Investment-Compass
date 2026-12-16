from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from domain.market import finite_number
from shared.base import KlineBar

SHANGHAI = ZoneInfo("Asia/Shanghai")


def local_now() -> datetime:
    return datetime.now(SHANGHAI).replace(tzinfo=None)


def day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def daily_bars(rows: list[dict], start: date, end: date) -> list[KlineBar]:
    """Use exchange time. Never synthesize missing OHLC, volumes or amounts."""
    now = local_now()
    valid = {}
    for row in rows:
        trade = day(row.get("date"))
        if not trade or not start <= trade <= end or datetime.combine(trade, time(15)) > now:
            continue
        values = [finite_number(row.get(k)) for k in ("open", "high", "low", "close", "volume", "amount")]
        if None in values:
            raise ValueError(f"{trade} 日线缺少行情字段")
        op, high, low, close, volume, amount = values
        if not (0 < low <= min(op, close) <= max(op, close) <= high and volume >= 0 and amount >= 0):
            raise ValueError(f"{trade} 日线价格或成交量异常")
        if trade in valid:
            raise ValueError(f"{trade} 重复交易日")
        valid[trade] = (values, finite_number(row.get("pct_chg")))
    days = sorted(valid, reverse=True)
    bars = []
    for i, trade in enumerate(days):
        (op, high, low, close, volume, amount), pct = valid[trade]
        if pct is None and i + 1 < len(days):
            pct = (close / valid[days[i + 1]][0][3] - 1) * 100
        ts = int(datetime.combine(trade, time(9, 30), SHANGHAI).timestamp() * 1000)
        bars.append(
            KlineBar(
                seq=i + 1,
                ts_open=ts,
                open=op,
                high=high,
                low=low,
                close=close,
                volume=volume,
                amount=amount,
                pct_chg=pct,
                closed=True,
            )
        )
    return bars
