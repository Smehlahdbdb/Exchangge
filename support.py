# -*- coding: utf-8 -*-
"""Чат поддержки Mini App: сообщения пользователей и ответы администратора."""

import re
import secrets

import database
import notifications
from orders import OrderError, clean

MAX_BODY = 2000
MIN_BODY = 1


def _now():
    return database.iso()


def _public_id():
    return secrets.token_urlsafe(12)


def _thread_row(row):
    return dict(row) if row else None


def get_thread(thread_id):
    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM support_threads WHERE id = ?", (int(thread_id),)).fetchone()
        return _thread_row(row)


def get_thread_by_public(public_id):
    if not public_id:
        return None
    with database.db_session() as conn:
        row = conn.execute(
            "SELECT * FROM support_threads WHERE public_id = ?", (str(public_id),)
        ).fetchone()
        return _thread_row(row)


def find_thread(telegram_id=None, guest_key=""):
    with database.db_session() as conn:
        if telegram_id:
            row = conn.execute(
                "SELECT * FROM support_threads WHERE telegram_id = ? ORDER BY id DESC LIMIT 1",
                (int(telegram_id),),
            ).fetchone()
            if row:
                return _thread_row(row)
        guest_key = str(guest_key or "").strip()
        if guest_key:
            row = conn.execute(
                "SELECT * FROM support_threads WHERE guest_key = ? ORDER BY id DESC LIMIT 1",
                (guest_key,),
            ).fetchone()
            return _thread_row(row)
    return None


def get_or_create_thread(telegram_id=None, guest_key="", customer_name=""):
    existing = find_thread(telegram_id=telegram_id, guest_key=guest_key)
    if existing:
        if customer_name and not existing.get("customer_name"):
            with database.db_session() as conn:
                conn.execute(
                    "UPDATE support_threads SET customer_name = ?, updated_at = ? WHERE id = ?",
                    (clean(customer_name, 80), _now(), existing["id"]),
                )
            existing["customer_name"] = clean(customer_name, 80)
        return existing
    now = _now()
    public_id = _public_id()
    with database.db_session() as conn:
        cur = conn.execute(
            """INSERT INTO support_threads (
                public_id, telegram_id, guest_key, customer_name, status,
                unread_admin, unread_user, last_message_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'open', 0, 0, ?, ?, ?)""",
            (
                public_id,
                int(telegram_id) if telegram_id else None,
                str(guest_key or ""),
                clean(customer_name, 80),
                now, now, now,
            ),
        )
        thread_id = cur.lastrowid
    return get_thread(thread_id)


def list_messages(thread_id, after_id=0, limit=200):
    with database.db_session() as conn:
        rows = conn.execute(
            """SELECT id, sender, body, created_at FROM support_messages
               WHERE thread_id = ? AND id > ? ORDER BY id ASC LIMIT ?""",
            (int(thread_id), int(after_id or 0), int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def public_messages(thread_id, after_id=0):
    return [
        {
            "id": m["id"],
            "sender": m["sender"],
            "body": m["body"],
            "created_at": m["created_at"],
        }
        for m in list_messages(thread_id, after_id=after_id)
    ]


def _normalize_body(value):
    text = clean(value, MAX_BODY)
    text = re.sub(r"\s+\n", "\n", text)
    if len(text) < MIN_BODY:
        raise OrderError("Напишите сообщение.", "empty_message", "body")
    return text


def user_send(thread, body, base_url=""):
    text = _normalize_body(body)
    now = _now()
    with database.db_session() as conn:
        conn.execute(
            "INSERT INTO support_messages (thread_id, sender, body, created_at) VALUES (?, 'user', ?, ?)",
            (thread["id"], text, now),
        )
        conn.execute(
            """UPDATE support_threads SET status = 'open', unread_admin = unread_admin + 1,
               last_message_at = ?, updated_at = ? WHERE id = ?""",
            (now, now, thread["id"]),
        )
    updated = get_thread(thread["id"])
    notifications.notify_admin_support(updated, text, base_url)
    return updated


def admin_reply(thread_id, body, base_url=""):
    text = _normalize_body(body)
    thread = get_thread(thread_id)
    if not thread:
        raise OrderError("Диалог не найден.", "not_found", None, 404)
    now = _now()
    with database.db_session() as conn:
        conn.execute(
            "INSERT INTO support_messages (thread_id, sender, body, created_at) VALUES (?, 'admin', ?, ?)",
            (thread["id"], text, now),
        )
        conn.execute(
            """UPDATE support_threads SET status = 'open', unread_user = unread_user + 1,
               unread_admin = 0, last_message_at = ?, updated_at = ? WHERE id = ?""",
            (now, now, thread["id"]),
        )
    return get_thread(thread["id"])


def mark_user_read(thread_id):
    with database.db_session() as conn:
        conn.execute(
            "UPDATE support_threads SET unread_user = 0 WHERE id = ?",
            (int(thread_id),),
        )


def mark_admin_read(thread_id):
    with database.db_session() as conn:
        conn.execute(
            "UPDATE support_threads SET unread_admin = 0 WHERE id = ?",
            (int(thread_id),),
        )


def list_threads(limit=50, unread_only=False):
    where = "WHERE unread_admin > 0" if unread_only else ""
    with database.db_session() as conn:
        rows = conn.execute(
            f"""SELECT * FROM support_threads {where}
                ORDER BY CASE WHEN unread_admin > 0 THEN 0 ELSE 1 END, updated_at DESC, id DESC
                LIMIT ?""",
            (int(limit),),
        ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            last = conn.execute(
                "SELECT body, sender, created_at FROM support_messages WHERE thread_id = ? ORDER BY id DESC LIMIT 1",
                (item["id"],),
            ).fetchone()
            item["last_body"] = last["body"] if last else ""
            item["last_sender"] = last["sender"] if last else ""
            items.append(item)
    return items


def unread_admin_count():
    with database.db_session() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(unread_admin), 0) AS c FROM support_threads"
        ).fetchone()
        return int(row["c"] or 0)


def close_thread(thread_id):
    thread = get_thread(thread_id)
    if not thread:
        raise OrderError("Диалог не найден.", "not_found", None, 404)
    with database.db_session() as conn:
        conn.execute(
            "UPDATE support_threads SET status = 'closed', unread_admin = 0, updated_at = ? WHERE id = ?",
            (_now(), int(thread_id)),
        )
    return get_thread(thread_id)
