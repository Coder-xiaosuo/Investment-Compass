"""Check the running stack. --model issues one real, minimal SSE chat and cleans its own session."""

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path

import httpx
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.config import settings
from shared.database import engine


async def check_checkpoint(thread):
    from langgraph.checkpoint.redis.aio import AsyncRedisSaver

    async with AsyncRedisSaver.from_conn_string(settings.REDIS_URL) as saver:
        config = {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}
        saved = await saver.aget_tuple(config)
        await saver.adelete_thread(thread)
        return saved is not None


def test_chat(client):
    title = "connectivity-" + uuid.uuid4().hex
    created = client.post("/api/chat/conversation", json={"title": title}).raise_for_status().json()["data"]
    cid = created["id"]
    path = f"/api/chat/conversation/{cid}/message"
    try:
        prompt = "本次是连通性测试。不要调用工具，只回复英文大写 OK。"
        with client.stream("POST", path + "/stream", json={"content": prompt}) as stream:
            stream.raise_for_status()
            events = [json.loads(line[5:]) for line in stream.iter_lines() if line.startswith("data:")]
        reply = "".join(e.get("chunk", "") for e in events).strip()
        messages = client.get(path).raise_for_status().json()["data"]["items"]
        for event in events:
            if event.get("error"):
                raise RuntimeError(f"模型服务 HTTP {event.get('status')}，{event.get('chunk')}")
        if not events[-1].get("done") or reply.strip("。.!！ ") != "OK":
            raise RuntimeError("模型未按要求返回 OK，请检查服务端日志")
        if (
            len(messages) != 2
            or messages[-1]["role"] != "assistant"
            or messages[-1]["content"].strip() != reply
        ):
            raise RuntimeError("消息流与数据库不一致")
        print("DeepSeek SSE and MySQL messages OK")
    finally:
        with engine.begin() as db:
            ctx = {"id": cid, "title": title}
            row = db.execute(
                text("SELECT thread_id FROM conversation WHERE id=:id AND title=:title FOR UPDATE"), ctx
            ).first()
            if row:
                db.execute(text("DELETE FROM message WHERE conversation_id=:id"), ctx)
                db.execute(text("DELETE FROM agent_threads WHERE conversation_id=:id"), ctx)
                db.execute(text("DELETE FROM conversation WHERE id=:id AND title=:title"), ctx)
        if row and row.thread_id:
            if asyncio.run(check_checkpoint(row.thread_id)):
                print("Redis checkpoint verified and cleared")
            else:
                raise RuntimeError("没有读到该线程的检查点")
        else:
            raise RuntimeError("测试会话未绑定线程")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", action="store_true")
    args = parser.parse_args()
    with httpx.Client(base_url="http://127.0.0.1:5173", timeout=90, trust_env=False) as client:
        ready = client.get("http://127.0.0.1:8002/ready")
        print(ready.json(), flush=True)
        ready.raise_for_status()
        client.get("/").raise_for_status()
        for path in ("/api/watchlist/list", "/api/chat/conversation/list"):
            if client.get(path).raise_for_status().json()["code"] != 0:
                raise RuntimeError(path)
        if args.model:
            test_chat(client)
