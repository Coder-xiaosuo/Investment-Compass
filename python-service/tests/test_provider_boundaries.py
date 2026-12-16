import unittest
from datetime import date, datetime
from unittest.mock import patch

from providers import get_provider
from providers.common import daily_bars
from providers.tushare_source import TushareProvider
from services.report_versions import snapshot


class ReportVersions(unittest.TestCase):
    def setUp(self):
        self.row = dict(
            symbol="000001",
            report_date="2024-03-31",
            roe=12,
            source="vendor",
            published_at=date(2024, 4, 29),
            revised_at=date(2024, 4, 29),
        )
        self.now = datetime(2026, 4, 1, 12)

    def test_visibility_and_restatement(self):
        first = snapshot(self.row, self.now)
        self.assertEqual(first["available_at"], datetime(2024, 4, 30))
        revised = snapshot(dict(self.row, roe=14, revised_at=date(2025, 4, 12)), self.now, first)
        self.assertEqual(revised["available_at"], datetime(2025, 4, 13))
        self.assertNotEqual(first["digest"], revised["digest"])
        self.assertEqual(snapshot(dict(self.row, roe=15), self.now, first)["available_at"], self.now)
        self.assertEqual(first["digest"], snapshot(self.row, datetime(2026, 5, 1))["digest"])

    def test_intraday_and_missing_dates(self):
        ts = datetime(2024, 4, 29, 16, 40)
        exact = snapshot(dict(self.row, published_at=ts, revised_at=ts), self.now)
        self.assertEqual(exact["available_at"], ts)
        self.assertEqual(snapshot(dict(self.row, revised_at=None), self.now)["available_at"], self.now)
        self.assertEqual(
            snapshot(dict(self.row, revised_at=None), ts)["available_at"], datetime(2024, 4, 30)
        )
        with self.assertRaises(ValueError):
            snapshot(dict(self.row, published_at=date(2024, 1, 1)), self.now)


class ProviderContract(unittest.TestCase):
    def test_tushare_statement_alignment(self):
        provider = TushareProvider("offline")
        meta = dict(end_date="20240331", ann_date="20240429")
        with patch.object(
            provider,
            "_query",
            side_effect=[
                [dict(meta, roe_waa=9.2), dict(meta, ann_date="20240426", roe_waa=9)],
                [dict(meta, total_revenue=120, n_income_attr_p=46)],
                [dict(meta, f_ann_date="20240501", n_cashflow_act=10)],
            ],
        ):
            (report,) = provider.reports("000001")
        self.assertEqual(report["roe"], 9.2)
        self.assertEqual(report["revenue"], 120)
        self.assertEqual(report["net_profit"], 46)
        self.assertNotIn("cash_flow_op", report)

    def test_no_silent_provider_change(self):
        self.assertEqual(get_provider("akshare").name, "akshare")
        with self.assertRaises(ValueError):
            get_provider("bad-name")
        with self.assertRaises(ValueError):
            TushareProvider(None)

    def test_tushare_market_cap_and_missing_multiples(self):
        provider = TushareProvider("offline")
        row = dict(
            trade_date="20241231",
            close=10,
            pe_ttm=None,
            pb=2,
            ps_ttm=3,
            total_mv=150,
            circ_mv=90,
            turnover_rate=0,
            volume_ratio=None,
        )
        with patch.object(provider, "_query", return_value=[row]):
            (valuation,) = provider.valuations("000001")
        self.assertEqual(valuation["market_cap"], 1500000)
        self.assertEqual(valuation["float_market_cap"], 900000)
        self.assertIsNone(valuation["pe_ttm"])
        self.assertEqual(valuation["turnover_rate"], 0)

    def test_volume_units_and_date_alignment(self):
        from services.market_data_service import bars_to_rows

        provider = TushareProvider("offline")
        day = date(2024, 6, 20)
        price = dict(trade_date="20240620", open=10, high=11, low=9, close=10, vol=8, amount=8, pct_chg=0)
        with patch.object(
            provider,
            "_query",
            side_effect=[
                [price],
                [dict(trade_date="20240620", adj_factor=1.2)],
                [dict(trade_date="20250102", adj_factor=2.4)],
            ],
        ):
            bars = provider.daily("000001", day, day)
        (row,) = bars_to_rows("000001", bars)
        self.assertEqual(row["trade_date"], day)
        self.assertEqual(row["close"], 5)
        self.assertEqual((row["volume"], row["amount"]), (800, 8000))
        with self.assertRaises(ValueError):
            daily_bars([dict(date=day, open=10, high=8, low=9, close=10, volume=1, amount=10)], day, day)


class AuditAndReplay(unittest.TestCase):
    def setUp(self):
        from sqlalchemy import create_engine, event
        from sqlalchemy.orm import Session

        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)

        @event.listens_for(engine, "before_cursor_execute", retval=True)
        def adapt_sql(conn, cursor, statement, params, context, executemany):
            return statement.replace(" FOR UPDATE", "").replace("ON DUPLICATE KEY UPDATE id=id", ""), params

        self.db = self.enterContext(Session(engine))
        for statement in [
            """CREATE TABLE stock_financial_version (
              id INTEGER PRIMARY KEY, symbol TEXT, report_date TEXT, source TEXT, published_at TEXT,
              publication_precision TEXT, revised_at TEXT, observed_at TEXT, available_at TEXT,
              availability_basis TEXT, document_url TEXT, digest TEXT UNIQUE, payload TEXT)""",
            "CREATE TABLE stock_metadata(symbol TEXT,stock_name TEXT)",
            "CREATE TABLE stock_financial(symbol TEXT, report_date TEXT, roe REAL, revenue REAL, net_profit REAL)",
            """CREATE TABLE market_data(symbol TEXT,trade_date TEXT,open REAL,high REAL,low REAL,
                    close REAL,volume INTEGER,amount REAL,timeframe TEXT,closed INTEGER)""",
            """CREATE TABLE stock_valuation_daily(symbol TEXT,trade_date TEXT,source TEXT,
                    close_price REAL,pe_ttm REAL,pb REAL,market_cap REAL)""",
        ]:
            self.db.connection().exec_driver_sql(statement)

    def test_reversion_keeps_both_changes_and_skips_replays(self):
        from services.report_versions import append, read

        original = dict(symbol="000001", report_date="2024-03-31", source="vendor", roe=10)
        for day, value in [(1, 10), (2, 11), (3, 10)]:
            instant = datetime(2024, 5, day, 14)
            row = dict(original, roe=value)
            self.assertEqual(append(self.db, [row], instant), 1)
            self.assertEqual(append(self.db, [row], instant), 0)
            versions = read(self.db, "000001", datetime(2024, 5, day, 15), all_versions=True)
            self.assertEqual(len(versions), day)
            self.assertEqual(versions[0]["roe"], value)
        self.assertEqual(read(self.db, "000001", datetime(2024, 5, 2, 15))[0]["roe"], 11)

    def test_independent_calendar_finds_simultaneous_gaps(self):
        from services import data_quality

        self.db.connection().exec_driver_sql(
            "INSERT INTO market_data VALUES('000001.SZ','2024-04-01',10,9,8,10,1,1,'1d',1)"
        )
        self.db.connection().exec_driver_sql(
            "INSERT INTO stock_valuation_daily VALUES('000001','2024-04-01','legacy',10,1,1,100)"
        )
        with (
            patch.object(data_quality, "local_now", return_value=datetime(2024, 4, 3)),
            patch.object(
                data_quality.trading_calendar_service,
                "load",
                return_value=[date(2024, 4, 1), date(2024, 4, 2)],
            ) as calendar,
        ):
            audit = data_quality.inspect_stock(self.db, "000001")
        calendar.assert_called_once_with(allow_refresh=False)
        errors = {(issue["issue_type"], issue["trade_date"]) for issue in audit["issues"]}
        self.assertIn(("GAP_DATE", "2024-04-02"), errors)
        self.assertIn(("GAP_VALUATION", "2024-04-01"), errors)
        self.assertIn(("INVALID_DAILY", "2024-04-01"), errors)
        self.assertIn(("LEGACY_VALUATION", "2024-04-01"), errors)
        self.assertEqual(audit["counts"]["verified_valuations"], 0)
