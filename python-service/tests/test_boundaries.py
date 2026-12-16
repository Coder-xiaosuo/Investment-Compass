"""Offline architecture and regression tests. No external data or model calls."""
import ast
import asyncio
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from domain.signals import evaluate_signal
from main import create_app
from services import chat_repository, chat_service, thread_service


class Boundaries(unittest.TestCase):
    def test_domain_stays_pure(self):
        for path in (Path(__file__).parents[1] / "domain").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom):
                    self.assertIn((node.module or "").split(".")[0], sys.stdlib_module_names | {"domain"})
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertIn(alias.name.split(".")[0], sys.stdlib_module_names | {"domain"})

    def test_only_live_routes(self):
        paths = create_app().openapi()["paths"]
        self.assertIn("/api/chat/conversation/{conv_id}/message/stream", paths)
        self.assertFalse(any(path.startswith("/api/demo/") for path in paths))

    def test_local_http_routes(self):
        client = TestClient(create_app())
        self.assertEqual(client.get("/health").json()["code"], 0)
        self.assertTrue(client.get("/api/style_profile/questions").json()["data"]["dimensions"])
        with patch.dict(os.environ, SETTINGS_INTERNAL_TOKEN=""):
            self.assertEqual(client.get("/api/settings/internal/full").json()["code"], 403)
        self.assertEqual(client.get("/api/demo/strategies").status_code, 404)
        card = client.post("/api/analysis/interpret", json={"symbol": "600519", "card_type": "chip"})
        self.assertEqual(card.status_code, 404)
        self.assertEqual(client.post("/api/chat/message").status_code, 404)
        self.assertEqual(client.post("/api/chat/conversation/1/message").status_code, 405)
        self.assertEqual(client.post("/api/settings/test-notification").status_code, 404)

    def test_signal_horizon_and_direction(self):
        bars = [{"high": 98, "low": 94, "close": 95}, {"high": 110, "low": 101, "close": 108}]
        result = evaluate_signal("SELL", 100, bars, 1)
        self.assertEqual(result["verdict"], "HIT")
        self.assertEqual(result["profit_ratio"], -0.05)
        self.assertFalse(evaluate_signal("HOLD", 100, bars, 1)["evaluated"])
        self.assertFalse(evaluate_signal("BUY", 0, bars, 1)["evaluated"])


class ChatStorage(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        # SQLite has no row-level FOR UPDATE. Only exercise rollback and counting here.
        @event.listens_for(engine, "before_cursor_execute", retval=True)
        def strip_lock(conn, cursor, statement, parameters, context, executemany):
            return statement.removesuffix(" FOR UPDATE"), parameters

        with engine.begin() as conn:
            conn.execute(text("""CREATE TABLE conversation (
                id INTEGER PRIMARY KEY, title TEXT, message_count INTEGER, token_count INTEGER CHECK(token_count < 100))"""))
            conn.execute(text("INSERT INTO conversation VALUES(1, '新会话', 0, 0)"))
            conn.execute(text("""CREATE TABLE message (
                id INTEGER PRIMARY KEY, conversation_id INTEGER, role TEXT, content TEXT, content_type TEXT,
                sequence INTEGER, parent_id INTEGER, card_data TEXT, token_count INTEGER,
                tool_name TEXT, tool_result TEXT, created_at TEXT, UNIQUE(conversation_id, sequence))"""))
        self.engine = engine
        self.enterContext(patch.object(chat_repository, "new_session", lambda: Session(engine)))

    def test_round_counts_once_and_links_parent(self):
        user = chat_repository.append_message(1, "user", "问题")
        reply = chat_repository.append_message(1, "assistant", "答", parent_id=user["id"])
        self.assertEqual(reply["parent_id"], user["id"])
        with self.engine.connect() as conn:
            self.assertEqual(tuple(conn.execute(text("SELECT title, message_count FROM conversation")).one()), ("问题", 2))
        self.assertEqual([m["sequence"] for m in chat_repository.get_messages(1)["items"]], [1, 2])

    def test_history_cursor_during_writes(self):
        for seq in range(1, 124):
            chat_repository.append_message(1, "user", str(seq))
        page = chat_repository.get_messages(1)
        items = page["items"]
        self.assertEqual((items[0]["sequence"], items[-1]["sequence"]), (74, 123))
        chat_repository.append_message(1, "assistant", "新回复")
        while page["has_more"]:
            page = chat_repository.get_messages(1, before=page["next_before"])
            items = page["items"] + items
        self.assertEqual([m["sequence"] for m in items], list(range(1, 124)))
        self.assertEqual(chat_repository.get_messages(1)["items"][-1]["sequence"], 124)
        self.assertEqual(chat_repository.get_messages(1, 2, 50)["items"][0]["sequence"], 51)

    def test_counter_failure_rolls_back_insert(self):
        with self.assertRaises(IntegrityError):
            chat_repository.append_message(1, "user", "问题", token_count=100)
        self.assertEqual(chat_repository.get_messages(1)["total"], 0)


class Streaming(unittest.IsolatedAsyncioTestCase):
    async def test_isolated_backtest_dates(self):
        from agents.value_assessment_agent import _get_backtest_asof, set_backtest_asof
        async def read(value):
            set_backtest_asof(value)
            await asyncio.sleep(0)
            return _get_backtest_asof()
        self.assertEqual(await asyncio.gather(read("2024-01-01"), read(None)), ["2024-01-01", None])

    async def test_first_turn_and_repeated_interrupt(self):
        async def events(content, **kwargs):
            yield {"type": "token", "content": "估值"}
            yield {"type": "interrupt", "data": {}}
            yield {"type": "done", "interrupted": True}

        with patch.dict(sys.modules, {"agents.main_agent": SimpleNamespace(astream_agent_events=events)}), \
                patch.object(chat_service, "append_message"), \
                patch.object(chat_service, "_persist_assistant_turn", return_value=False) as save, \
                patch.object(thread_service, "get_resumable_thread", return_value="abc"), \
                patch.object(thread_service, "mark_interrupted") as interrupted:
            for stream in (chat_service.stream_agent_reply(1, "分析", "abc", interval_s=0),
                           chat_service.resume_agent_reply(1, [{"type": "approve"}], interval_s=0)):
                frames = [json.loads(frame.removeprefix("data: ")) async for frame in stream]
                self.assertEqual(frames[0]["chunk"], "估值")
                self.assertEqual(frames[1]["thread_id"], "abc")
                self.assertEqual(frames[-1], {"done": True})
            self.assertEqual(interrupted.call_count, 2)
            save.assert_called_once()

    async def test_provider_error_is_visible_without_leaking_raw_error(self):
        async def events(content, **kwargs):
            exc = RuntimeError("sensitive details")
            exc.status_code = 402
            raise exc
            yield

        with patch.dict(sys.modules, {"agents.main_agent": SimpleNamespace(astream_agent_events=events)}), \
                patch.object(chat_service, "append_message"), \
                patch.object(chat_service, "_persist_assistant_turn") as save, \
                patch.object(thread_service, "mark_cancelled") as cancelled:
            stream = chat_service.stream_agent_reply(1, "分析", "abc", interval_s=0)
            frames = [json.loads(frame.removeprefix("data: ")) async for frame in stream]
            self.assertIn("余额不足",frames[0]["chunk"])
            self.assertNotIn("sensitive",str(frames))
            self.assertTrue(frames[-1]["failed"])
            save.assert_not_called()
            cancelled.assert_called_once_with("abc")
