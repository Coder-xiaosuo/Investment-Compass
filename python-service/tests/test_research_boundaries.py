"""Run adapters with isolated SQLite tables and explicit HTTP contract fixtures."""
import json
import unittest
from datetime import date, datetime
from unittest.mock import patch

import httpx
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from agents.value_valuation.scorer import score
from agents.watchlist import add_watchlist, list_watchlist, remove_watchlist
from services import backtest_service, financial_data_service as financial, industry_service
from services import market_data_service, valuation_service as valuation
from services.research_data import ResearchData


class Metrics(unittest.TestCase):
    def test_eastmoney_labels_and_units(self):
        rows = valuation.parse_valuations(pd.DataFrame([{
            "数据日期": date(2024, 6, 28), "市盈率-动态": 40, "PE(TTM)": 20, "PE(静)": 30,
            "总市值": 2300000000, "市净率": float("inf"), "当日收盘价": 10,
        }, {"数据日期": "2024-06-27", "市盈率-动态": 19, "市净率": 0}]), "000001.SZ")
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[0]["pe_ttm"])
        self.assertEqual(rows[0]["pb"], 0)
        self.assertEqual(rows[1]["market_cap"], 2300000000)
        self.assertEqual(rows[1]["pe_ttm"], 20)
        self.assertEqual(rows[1]["pe_static"], 30)
        self.assertIsNone(rows[1]["pb"])
        self.assertEqual(rows[1]["trade_date"], "2024-06-28")

    def test_no_score_for_missing_or_negative_multiples(self):
        self.assertEqual(score({"pe_ttm": -5, "pb": -1}), {})
        result = score({"roe": 25, "pb": 2})
        self.assertIsNone(result["dimensions"]["成长性"]["score"])
        self.assertEqual(result["dimensions"]["成长性"]["weight"], 0)
        self.assertAlmostEqual(sum(v["weight"] for v in result["dimensions"].values()), 100)

    def test_duplicate_financial_rows_and_invalid_numbers(self):
        frame = pd.DataFrame({"指标": ["净资产收益率(ROE)", "净资产收益率(ROE)", "归母净利润", "营业总收入"],
                              "20240331": [float("nan"), 17.0, 0, float("inf")]})
        row, = financial._parse_financial_df(frame, "000001")
        self.assertEqual(row["roe"], 17)
        self.assertEqual(row["net_profit"], 0)
        self.assertNotIn("revenue", row)
        self.assertTrue(financial._report_fresh(date.today()))


class HistoricalQueries(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        for service in (financial, industry_service, valuation, market_data_service, backtest_service):
            self.enterContext(patch.object(service, "new_session", lambda: Session(engine)))
        for target in ("services.industry_service.sync_industry", "services.financial_data_service.get_provider",
                       "services.valuation_service.fetch_valuations", "services.kline_reader._fetch_live_kline_bars"):
            call = self.enterContext(patch(target, side_effect=AssertionError("online request")))
            self.addCleanup(call.assert_not_called)
        with engine.begin() as db:
            for sql in [
                """CREATE TABLE stock_financial_version(id INTEGER PRIMARY KEY,symbol TEXT,report_date TEXT,
                   source TEXT, published_at TEXT, publication_precision TEXT,revised_at TEXT,observed_at TEXT,
                   available_at TEXT, availability_basis TEXT, document_url TEXT,digest TEXT,payload TEXT)""",
                """CREATE TABLE stock_financial(symbol TEXT,report_date TEXT,report_type TEXT,
                   roe REAL,created_at TEXT,updated_at TEXT)""",
                """INSERT INTO stock_financial VALUES
                ('000001','2023-12-31','Q4',10,'2024-04-20','2024-04-20'),
                ('000001','2024-03-31','Q1',20,'2024-04-21','2024-06-20 16:00:00'),
                ('000001','2024-06-30','Q2',30,'2024-07-21','2024-07-21')""",
                """CREATE TABLE stock_industry(symbol TEXT,stock_name TEXT,industry_l1 TEXT,
                   industry_l2 TEXT,industry_l3 TEXT,effective_date TEXT)""",
                """INSERT INTO stock_industry VALUES
                ('000001','平安银行','金融',NULL,NULL,'2024-02-01'),
                ('000001','平安银行','银行',NULL,NULL,'2024-07-01')""",
                "CREATE TABLE stock_valuation_daily(symbol TEXT,trade_date TEXT,source TEXT,pe_ttm REAL)",
                """INSERT INTO stock_valuation_daily VALUES
                ('000001','2024-06-18','akshare_stock_value_em',15),
                ('000001','2024-06-19','akshare_em',33),
                ('000001','2024-06-21','akshare_stock_value_em',20)""",
                """CREATE TABLE market_data(symbol TEXT,trade_date TEXT,timeframe TEXT,ts_open INTEGER,
                   open REAL,high REAL,low REAL,close REAL,volume INTEGER,amount REAL,pct_chg REAL,closed INT)""",
            ]:
                db.execute(text(sql))
            for i, symbol, closed in [(18, "000001", 1), (19, "000001.SZ", 0), (20, "000001.SZ", 1),
                                      (20, "000001", 1), (21, "000001", 1), (21, "000001.SZ", 1)]:
                db.execute(text("""INSERT INTO market_data VALUES
                    (:symbol,:day,'1d',1718841600000,10,11,9,10,300,NULL,0,:closed)"""),
                    {"symbol": symbol, "day": f"2024-06-{i}", "closed": closed})

            from services.report_versions import snapshot
            for period, roe, observed in [("2023-12-31",10,"2024-04-20"),("2024-03-31",20,"2024-06-20 16:00:00"),
                                            ("2024-06-30",30,"2024-08-31")]:
                row = snapshot(dict(symbol="000001",report_date=period,roe=roe),datetime.fromisoformat(observed))
                db.execute(text("INSERT INTO stock_financial_version ("+",".join(row)+") VALUES ("+
                                ",".join(":"+k for k in row)+")"), row)

    def test_revision_and_close_cutoff(self):
        snapshot = ResearchData("000001.sz", "2024-06-20")
        self.assertEqual(snapshot.financials()["roe"], 10)
        self.assertEqual(ResearchData("000001", "2024-06-21").financials()["roe"], 20)
        self.assertEqual(ResearchData("000001", "2024-07-25").financials()["roe"], 20)
        self.assertEqual(snapshot.industry()["industryL1"], "金融")
        self.assertEqual(snapshot.valuation()["pe_ttm"], 15)

    def test_empty_history_stays_offline(self):
        data = ResearchData("000002", "2024-06-20")
        self.assertEqual(data.reports()["reports"], [])
        self.assertEqual(data.valuation(), {})
        self.assertEqual(data.industry(), {})
        self.assertIsNone(data.technical_bars(10))
        with self.assertRaises(ValueError):
            ResearchData("000001", "")
        with self.assertRaises(ValueError):
            ResearchData("000001.SH")

    def test_replay_excludes_future_open_and_duplicate_days(self):
        bars = backtest_service._fetch_bars_asof("000001", "2024-06-20")
        self.assertEqual([b["trade_date"] for b in bars], ["2024-06-18", "2024-06-20"])
        self.assertIsNone(bars[-1]["amount"])
        self.assertEqual(len(ResearchData("000001", "2024-06-20").technical_bars(2)), 2)
        future = backtest_service._fetch_future_bars("000001", "2024-06-20")
        self.assertEqual([b["trade_date"] for b in future], ["2024-06-21"])


class ReplaySafety(unittest.IsolatedAsyncioTestCase):
    async def test_missing_financials_do_not_call_model(self):
        from agents.value_assessment_agent import run_value_assessment_llm
        with patch.object(ResearchData, "financials", return_value={"error": "无时点财报"}), \
                patch("shared.config.get_llm") as model:
            result = await run_value_assessment_llm("000001", as_of="2024-06-20")
            self.assertTrue(result["error"])
            model.assert_not_called()

    async def test_technical_failure_stops_graph_before_decision(self):
        from agents.technical_analysis_agent import build_technical_analysis_agent
        graph = build_technical_analysis_agent()["runnable"]
        with patch.object(ResearchData, "technical_bars", return_value=None) as reader, \
                patch("agents.technical_analysis_agent._save_decision_card") as save:
            result = await graph.ainvoke({"messages": [{"role": "user", "content": json.dumps(
                {"stock_identifier": "000001", "as_of": "2024-06-20"})}], "backtest_mode": True})
            self.assertTrue(result["structured_response"]["error"])
            reader.assert_called_once()
            save.assert_not_called()


class WatchlistContract(unittest.TestCase):
    @staticmethod
    def response(data):
        return httpx.Response(200, json={"code": 0, "data": data}, request=httpx.Request("GET", "http://test"))

    @patch("services.watchlist_service.httpx.request")
    def test_exact_lookup_and_group(self, request):
        row = {"symbol": "000001", "symbolName": "平安银行", "groupName": "银行"}
        request.side_effect = [self.response([{"symbol": "000001", "stockName": "平安银行"}]),
                               self.response(row), self.response(False)]
        result = json.loads(add_watchlist.invoke({"stock_identifier": "平安银行", "group_name": "银行"}))
        self.assertTrue(result["success"])
        self.assertEqual(request.call_args.kwargs["json"], {"symbol": "000001", "groupName": "银行"})
        self.assertTrue(request.call_args.args[1].endswith("/watchlist/add"))
        self.assertFalse(json.loads(remove_watchlist.invoke({"stock_identifier": "000001"}))["success"])
        self.assertIsNone(request.call_args.kwargs["json"]["groupName"])

    @patch("services.watchlist_service.httpx.request")
    def test_timeout_and_ambiguous_names_never_mutate(self, request):
        request.side_effect = [httpx.ConnectError("offline"), self.response([
            {"symbol": "000001", "stockName": "平安银行"}, {"symbol": "601318", "stockName": "中国平安"}])]
        for name in ("000001", "平安"):
            self.assertFalse(json.loads(add_watchlist.invoke({"stock_identifier": name}))["success"])
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.args[0], "GET")

    @patch("services.watchlist_service.httpx.request")
    def test_zero_is_not_missing(self, request):
        request.return_value = self.response([{"symbol": "000001", "groupName": "默认", "changePct": 0}])
        message = json.loads(list_watchlist.invoke({}))["message"]
        self.assertIn("—", message)
        self.assertIn("+0.00%", message)


if __name__ == "__main__":
    unittest.main()
