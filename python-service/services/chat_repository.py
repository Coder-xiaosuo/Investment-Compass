"""Conversation storage. Agent execution must never hold a database connection."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import text

from shared.database import new_session

MESSAGE_FIELDS = [
    "id", "conversation_id", "role", "content", "content_type", "card_data",
    "token_count", "sequence", "parent_id", "tool_name", "tool_result", "created_at",
]


def _row_to_dict(row, cols: list[str]) -> dict[str, Any]:
    d = {}
    for col in cols:
        val = getattr(row, col, None)
        if isinstance(val, datetime):
            val = val.strftime("%Y-%m-%d %H:%M:%S")
        d[col] = val
    return d


def create_conversation(title: str = "新会话", kind: str = "analysis") -> dict:
    session = new_session()
    try:
        # 右侧对话（panel）默认标题："新对话 + 序号"（按同 kind 已有数量递增）
        if kind == "panel" and title in ("", "新会话"):
            count = session.execute(
                text("SELECT COUNT(*) FROM conversation WHERE kind = :kind"),
                {"kind": kind},
            ).scalar() or 0
            title = f"新对话 {count + 1}"
        result = session.execute(
            text("INSERT INTO conversation (title, status, kind) VALUES (:title, 1, :kind)"),
            {"title": title, "kind": kind},
        )
        session.commit()
        conv_id = result.lastrowid
        row = session.execute(
            text("SELECT * FROM conversation WHERE id = :cid"),
            {"cid": conv_id},
        ).fetchone()
        cols = ["id", "title", "user_id", "status", "kind", "summary", "token_count", "message_count", "context_tokens", "created_at", "updated_at"]
        return _row_to_dict(row, cols) if row else {"id": conv_id, "title": title, "status": 1, "kind": kind, "message_count": 0}
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def list_conversations(status: int = 1, kind: str | None = None) -> list[dict]:
    session = new_session()
    try:
        if kind:
            rows = session.execute(
                text("SELECT * FROM conversation WHERE status = :status AND kind = :kind ORDER BY updated_at DESC"),
                {"status": status, "kind": kind},
            ).fetchall()
        else:
            rows = session.execute(
                text("SELECT * FROM conversation WHERE status = :status ORDER BY updated_at DESC"),
                {"status": status},
            ).fetchall()
        cols = ["id", "title", "user_id", "status", "kind", "summary", "token_count", "message_count", "context_tokens", "created_at", "updated_at"]
        return [_row_to_dict(r, cols) for r in rows]
    finally:
        session.close()


def rename_conversation(conv_id: int, title: str) -> bool:
    """重命名会话标题（右侧对话栏顶部 ✎ 编辑）。"""
    session = new_session()
    try:
        result = session.execute(
            text("UPDATE conversation SET title = :t WHERE id = :cid"),
            {"t": title, "cid": conv_id},
        )
        session.commit()
        return result.rowcount > 0
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_conversation(conv_id: int) -> Optional[dict]:
    session = new_session()
    try:
        row = session.execute(
            text("SELECT * FROM conversation WHERE id = :cid"),
            {"cid": conv_id},
        ).fetchone()
        if not row:
            return None
        cols = ["id", "title", "user_id", "status", "kind", "summary", "token_count", "message_count", "context_tokens", "created_at", "updated_at"]
        return _row_to_dict(row, cols)
    finally:
        session.close()


def archive_conversation(conv_id: int) -> bool:
    session = new_session()
    try:
        result = session.execute(
            text("UPDATE conversation SET status = 2 WHERE id = :cid"),
            {"cid": conv_id},
        )
        session.commit()
        return result.rowcount > 0
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def delete_conversation(conv_id: int) -> bool:
    session = new_session()
    try:
        session.execute(
            text("DELETE FROM message WHERE conversation_id = :cid"),
            {"cid": conv_id},
        )
        result = session.execute(
            text("DELETE FROM conversation WHERE id = :cid"),
            {"cid": conv_id},
        )
        session.commit()
        return result.rowcount > 0
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_messages(conv_id: int, page: int | None = None, page_size: int = 50,
                 before: int | None = None) -> dict:
    """Latest window by default. Explicit page preserves the older ascending API."""
    if page is not None and before is not None:
        raise ValueError("不能同时使用 page 和 before")
    params = {"cid": conv_id, "lim": page_size + 1}
    sql = "SELECT * FROM message WHERE conversation_id = :cid"
    if before is not None:
        sql += " AND sequence < :before"
        params["before"] = before
    if page is None:
        sql += " ORDER BY sequence DESC LIMIT :lim"
    else:
        sql += " ORDER BY sequence ASC LIMIT :lim OFFSET :off"
        params["off"] = (page - 1) * page_size
    with new_session() as session:
        rows = session.execute(text(sql), params).fetchall()
        total = session.execute(
            text("SELECT COUNT(*) FROM message WHERE conversation_id = :cid"), {"cid": conv_id},
        ).scalar_one()
    items = [_row_to_dict(row, MESSAGE_FIELDS) for row in rows[:page_size]]
    if page is None:
        items.reverse()
    more = len(rows) > page_size
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "has_more": more, "next_before": items[0]["sequence"] if more and page is None else None}


def append_message(
    conv_id: int,
    role: str,
    content: str,
    content_type: str = "text",
    parent_id: int | None = None,
    card_data: dict | None = None,
    token_count: int | None = None,
) -> dict:
    """Serialize sequence allocation per conversation and commit all counters together."""
    with new_session() as session, session.begin():
        # Lock the parent first, including when no message exists yet.
        title = session.execute(
            text("SELECT title FROM conversation WHERE id = :cid FOR UPDATE"),
            {"cid": conv_id},
        ).scalar_one()
        sequence = session.execute(
            text("SELECT COALESCE(MAX(sequence), 0) + 1 FROM message WHERE conversation_id = :cid"),
            {"cid": conv_id},
        ).scalar_one()
        if role == "user" and title == "新会话":
            title = content[:20] + ("..." if len(content) > 20 else "")
        params = {
            "cid": conv_id, "role": role, "content": content, "ctype": content_type,
            "seq": sequence, "pid": parent_id, "title": title, "tok": token_count or 0,
            "card": json.dumps(card_data, ensure_ascii=False) if card_data else None,
        }
        result = session.execute(text("""
            INSERT INTO message (conversation_id, role, content, content_type, sequence, parent_id, card_data, token_count)
            VALUES (:cid, :role, :content, :ctype, :seq, :pid, :card, :tok)
        """), params)
        session.execute(text("""
            UPDATE conversation
            SET title = :title, message_count = message_count + 1, token_count = token_count + :tok
            WHERE id = :cid
        """), params)
        row = session.execute(
            text("SELECT * FROM message WHERE id = :mid"), {"mid": result.lastrowid},
        ).one()
        return _row_to_dict(row, MESSAGE_FIELDS)


def update_context_tokens(conv_id: int, context_tokens: int) -> None:
    """落库会话当前上下文占用（真实模型 input_tokens）。"""
    session = new_session()
    try:
        session.execute(
            text("UPDATE conversation SET context_tokens = :tok WHERE id = :cid"),
            {"tok": int(context_tokens), "cid": conv_id},
        )
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
