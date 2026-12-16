"""Tushare Pro over HTTPS. Use the caller's own entitlement and no implicit vendor switch."""

import httpx

from domain.disclosure import parse_report_type
from domain.market import finite_number, stock_exchange
from providers.common import daily_bars, day, local_now


def scaled(value, factor):
    number = finite_number(value)
    return number * factor if number is not None else None


class TushareProvider:
    name = "tushare"

    def __init__(self, token):
        if not token or not token.strip():
            raise ValueError("未配置 Tushare token")
        self._token = token.strip()

    def _query(self, api, code, fields, **params):
        ts_code = f"{code}.{stock_exchange(code)}"
        response = httpx.post(
            "https://api.tushare.pro",
            json={
                "api_name": api,
                "token": self._token,
                "params": {"ts_code": ts_code, **params},
                "fields": "ts_code," + fields,
            },
            timeout=30,
        )
        response.raise_for_status()
        body = response.json()
        if body.get("code") != 0 or not body.get("data"):
            raise RuntimeError(f"Tushare {api} 返回错误 {body.get('code')}")
        data = body["data"]
        rows = [dict(zip(data["fields"], item, strict=True)) for item in data["items"]]
        if any(row.get("ts_code") != ts_code for row in rows):
            raise ValueError("Tushare 数据代码不匹配")
        return rows

    def valuations(self, code):
        fields = "trade_date,close,pe_ttm,pb,ps_ttm,total_mv,circ_mv,turnover_rate,volume_ratio"
        rows = self._query("daily_basic", code, fields)
        result = []
        for row in rows:
            trade = day(row["trade_date"])
            if not trade or trade > local_now().date():
                continue
            result.append(
                dict(
                    symbol=code,
                    trade_date=trade.isoformat(),
                    source="tushare_daily_basic",
                    close_price=finite_number(row["close"]),
                    pe_static=None,
                    market_cap=scaled(row["total_mv"], 10000),
                    float_market_cap=scaled(row["circ_mv"], 10000),
                    **{
                        k: finite_number(row[k])
                        for k in ("pe_ttm", "pb", "ps_ttm", "turnover_rate", "volume_ratio")
                    },
                )
            )
        return sorted(result, key=lambda row: row["trade_date"])

    def reports(self, code):
        mapping = {
            "roe": "roe_waa",
            "debt_ratio": "debt_to_assets",
            "current_ratio": "current_ratio",
            "quick_ratio": "quick_ratio",
            "gross_margin": "grossprofit_margin",
            "net_margin": "netprofit_margin",
            "eps": "eps",
            "bvps": "bps",
            "cfps": "ocfps",
            "revenue_growth": "tr_yoy",
            "profit_growth": "netprofit_yoy",
        }
        rows = self._query("fina_indicator", code, "ann_date,end_date," + ",".join(mapping.values()))
        # Consolidated statements only. Never apply a revised statement to
        # an indicator row with an earlier or unknown publication date.
        statements = {}
        for api, fields in (
            ("income", {"revenue": "total_revenue", "net_profit": "n_income_attr_p"}),
            ("cashflow", {"cash_flow_op": "n_cashflow_act"}),
        ):
            seen = set()
            for item in self._query(
                api, code, "end_date,ann_date,f_ann_date," + ",".join(fields.values()), report_type="1"
            ):
                published = day(item.get("f_ann_date")) or day(item.get("ann_date"))
                key = (day(item["end_date"]), published)
                if not all(key):
                    continue
                values = {k: finite_number(item.get(v)) for k, v in fields.items()}
                if key in seen and any(statements[key][k] != value for k, value in values.items()):
                    raise ValueError(f"Tushare {api} 同一公告日存在冲突值")
                statements.setdefault(key, {}).update(values)
                seen.add(key)
        result = {}
        for row in rows:
            period = day(row["end_date"])
            if (
                not period
                or period > local_now().date()
                or period.strftime("%m%d") not in ("0331", "0630", "0930", "1231")
            ):
                continue
            published = day(row["ann_date"])
            # ann_date alone does not identify the revision. Use local observation as the visibility floor.
            record = dict(
                symbol=code,
                report_date=period.isoformat(),
                published_at=published,
                source="tushare_fina_indicator",
                report_type=parse_report_type(period.strftime("%Y%m%d")),
                **statements.get((period, published), {}),
                **{k: finite_number(row.get(v)) for k, v in mapping.items()},
            )
            existing = result.get(period)
            if existing and existing["published_at"] == published and existing != record:
                raise ValueError("Tushare 同一公告日存在冲突指标")
            if not existing or str(published or "") > str(existing["published_at"] or ""):
                result[period] = record
        return [result[period] for period in sorted(result)]

    def daily(self, code, start, end, *, route=None):
        params = dict(start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"))
        prices = self._query("daily", code, "trade_date,open,high,low,close,vol,amount,pct_chg", **params)
        if not prices:
            return []
        factors = {
            row["trade_date"]: finite_number(row["adj_factor"])
            for row in self._query("adj_factor", code, "trade_date,adj_factor", **params)
        }
        # Historical chunks must all use the same latest adjustment factor.
        latest = self._query(
            "adj_factor", code, "trade_date,adj_factor", end_date=local_now().strftime("%Y%m%d"), limit=1
        )
        anchor = finite_number(latest[0]["adj_factor"]) if latest else None
        if not anchor or anchor <= 0:
            raise ValueError("缺少复权基准")
        rows = []
        for row in prices:
            factor = factors.get(row["trade_date"])
            if not factor or factor <= 0:
                raise ValueError("复权因子不完整")
            rows.append(
                dict(
                    date=row["trade_date"],
                    volume=scaled(row["vol"], 100),
                    amount=scaled(row["amount"], 1000),
                    pct_chg=row["pct_chg"],
                    **{k: scaled(row[k], factor / anchor) for k in ("open", "high", "low", "close")},
                )
            )
        return daily_bars(rows, start, end)
