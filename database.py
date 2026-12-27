# -*- coding: utf-8 -*-
"""SQLite-хранилище ShadowEchange (общее для сайта, Mini App и Telegram-бота)."""

import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

import config

_state = {
    "db_path": str(Path(config.INSTANCE_DIR) / "shadowechange.sqlite3"),
    "instance_dir": str(config.INSTANCE_DIR),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_number TEXT NOT NULL UNIQUE,
    public_token TEXT NOT NULL UNIQUE,
    direction TEXT NOT NULL CHECK(direction IN ('sell', 'buy', 'swap')),
    asset TEXT NOT NULL,
    network TEXT NOT NULL,
    fiat TEXT NOT NULL DEFAULT '',
    receive_asset TEXT NOT NULL DEFAULT '',
    receive_network TEXT NOT NULL DEFAULT '',
    amount_send TEXT NOT NULL,
    amount_receive TEXT NOT NULL,
    google_rate TEXT NOT NULL,
    customer_rate TEXT NOT NULL,
    fee_percent TEXT NOT NULL,
    usd_volume TEXT NOT NULL DEFAULT '0',
    fee_value_fiat TEXT NOT NULL DEFAULT '0',
    quote_expires_at TEXT NOT NULL,
    status TEXT NOT NULL,
    telegram_id INTEGER,
    customer_name TEXT NOT NULL,
    contact_telegram TEXT NOT NULL DEFAULT '',
    contact_email TEXT NOT NULL DEFAULT '',
    bank_name TEXT NOT NULL DEFAULT '',
    payout_recipient TEXT NOT NULL DEFAULT '',
    payout_details TEXT NOT NULL DEFAULT '',
    deposit_address TEXT NOT NULL DEFAULT '',
    tx_hash TEXT NOT NULL DEFAULT '',
    tx_submitted_at TEXT,
    payout_wallet TEXT NOT NULL DEFAULT '',
    payer_bank TEXT NOT NULL DEFAULT '',
    payer_name TEXT NOT NULL DEFAULT '',
    payment_bank TEXT NOT NULL DEFAULT '',
    payment_recipient TEXT NOT NULL DEFAULT '',
    payment_details TEXT NOT NULL DEFAULT '',
    payment_amount TEXT NOT NULL DEFAULT '',
    payment_note TEXT NOT NULL DEFAULT '',
    proof_payer_name TEXT NOT NULL DEFAULT '',
    proof_payer_bank TEXT NOT NULL DEFAULT '',
    proof_reference TEXT NOT NULL DEFAULT '',
    proof_note TEXT NOT NULL DEFAULT '',
    proof_file TEXT NOT NULL DEFAULT '',
    proof_submitted_at TEXT,
    payout_tx_hash TEXT NOT NULL DEFAULT '',
    payout_reference TEXT NOT NULL DEFAULT '',
    client_note TEXT NOT NULL DEFAULT '',
    admin_comment TEXT NOT NULL DEFAULT '',
    reject_reason TEXT NOT NULL DEFAULT '',
    terms_version TEXT NOT NULL DEFAULT '',
    accepted_at TEXT NOT NULL DEFAULT '',
    accepted_ip TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at);
CREATE INDEX IF NOT EXISTS idx_orders_telegram ON orders(telegram_id);

CREATE TABLE IF NOT EXISTS order_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_order ON order_events(order_id);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    text TEXT NOT NULL,
    reply_markup TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_ts REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    sent_at TEXT,
    error TEXT NOT NULL DEFAULT '',
    telegram_message_id INTEGER
);

CREATE INDEX IF NOT EXISTS idx_notifications_status ON notifications(status, next_attempt_ts);

CREATE TABLE IF NOT EXISTS bot_sessions (
    telegram_id INTEGER PRIMARY KEY,
    state TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS support_threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT NOT NULL UNIQUE,
    telegram_id INTEGER,
    guest_key TEXT NOT NULL DEFAULT '',
    customer_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    unread_admin INTEGER NOT NULL DEFAULT 0,
    unread_user INTEGER NOT NULL DEFAULT 0,
    last_message_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_support_threads_tg ON support_threads(telegram_id);
CREATE INDEX IF NOT EXISTS idx_support_threads_guest ON support_threads(guest_key);
CREATE INDEX IF NOT EXISTS idx_support_threads_updated ON support_threads(updated_at);

CREATE TABLE IF NOT EXISTS support_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id INTEGER NOT NULL REFERENCES support_threads(id) ON DELETE CASCADE,
    sender TEXT NOT NULL CHECK(sender IN ('user', 'admin')),
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_support_messages_thread ON support_messages(thread_id, id);
"""


def configure(db_path=None, instance_dir=None):
    """Переключает каталог данных (используется приложением и тестами)."""
    if instance_dir:
        directory = Path(instance_dir)
        _state["instance_dir"] = str(directory)
        if not db_path:
            _state["db_path"] = str(directory / "shadowechange.sqlite3")
    if db_path:
        path = Path(db_path)
        _state["db_path"] = str(path)
        if not instance_dir:
            _state["instance_dir"] = str(path.parent)
    Path(_state["db_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(_state["instance_dir"]).mkdir(parents=True, exist_ok=True)


def get_db_path():
    return _state["db_path"]


def get_instance_dir():
    directory = Path(_state["instance_dir"])
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def now_utc():
    return datetime.now(timezone.utc)


def iso(dt=None):
    dt = dt or now_utc()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def connect():
    conn = sqlite3.connect(_state["db_path"], timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 8000")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.OperationalError:
        pass
    return conn


@contextmanager
def db_session():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _columns(conn, table):
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def _orders_sql(conn):
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'orders'").fetchone()
    return (row["sql"] if row else "") or ""


def migrate_db(conn):
    """Доводит существующую базу до текущей схемы: swap, новые колонки, GRAM, поддержка."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS support_threads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            public_id TEXT NOT NULL UNIQUE,
            telegram_id INTEGER,
            guest_key TEXT NOT NULL DEFAULT '',
            customer_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            unread_admin INTEGER NOT NULL DEFAULT 0,
            unread_user INTEGER NOT NULL DEFAULT 0,
            last_message_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_support_threads_tg ON support_threads(telegram_id);
        CREATE INDEX IF NOT EXISTS idx_support_threads_guest ON support_threads(guest_key);
        CREATE INDEX IF NOT EXISTS idx_support_threads_updated ON support_threads(updated_at);
        CREATE TABLE IF NOT EXISTS support_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id INTEGER NOT NULL REFERENCES support_threads(id) ON DELETE CASCADE,
            sender TEXT NOT NULL CHECK(sender IN ('user', 'admin')),
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_support_messages_thread ON support_messages(thread_id, id);
        """
    )
    sql = _orders_sql(conn)
    cols = _columns(conn, "orders") if sql else []
    needs_rebuild = bool(sql) and ("'swap'" not in sql or "receive_asset" not in cols)
    if needs_rebuild:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.executescript(
            """
            CREATE TABLE orders_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_number TEXT NOT NULL UNIQUE,
                public_token TEXT NOT NULL UNIQUE,
                direction TEXT NOT NULL CHECK(direction IN ('sell', 'buy', 'swap')),
                asset TEXT NOT NULL,
                network TEXT NOT NULL,
                fiat TEXT NOT NULL DEFAULT '',
                receive_asset TEXT NOT NULL DEFAULT '',
                receive_network TEXT NOT NULL DEFAULT '',
                amount_send TEXT NOT NULL,
                amount_receive TEXT NOT NULL,
                google_rate TEXT NOT NULL,
                customer_rate TEXT NOT NULL,
                fee_percent TEXT NOT NULL,
                usd_volume TEXT NOT NULL DEFAULT '0',
                fee_value_fiat TEXT NOT NULL DEFAULT '0',
                quote_expires_at TEXT NOT NULL,
                status TEXT NOT NULL,
                telegram_id INTEGER,
                customer_name TEXT NOT NULL,
                contact_telegram TEXT NOT NULL DEFAULT '',
                contact_email TEXT NOT NULL DEFAULT '',
                bank_name TEXT NOT NULL DEFAULT '',
                payout_recipient TEXT NOT NULL DEFAULT '',
                payout_details TEXT NOT NULL DEFAULT '',
                deposit_address TEXT NOT NULL DEFAULT '',
                tx_hash TEXT NOT NULL DEFAULT '',
                tx_submitted_at TEXT,
                payout_wallet TEXT NOT NULL DEFAULT '',
                payer_bank TEXT NOT NULL DEFAULT '',
                payer_name TEXT NOT NULL DEFAULT '',
                payment_bank TEXT NOT NULL DEFAULT '',
                payment_recipient TEXT NOT NULL DEFAULT '',
                payment_details TEXT NOT NULL DEFAULT '',
                payment_amount TEXT NOT NULL DEFAULT '',
                payment_note TEXT NOT NULL DEFAULT '',
                proof_payer_name TEXT NOT NULL DEFAULT '',
                proof_payer_bank TEXT NOT NULL DEFAULT '',
                proof_reference TEXT NOT NULL DEFAULT '',
                proof_note TEXT NOT NULL DEFAULT '',
                proof_file TEXT NOT NULL DEFAULT '',
                proof_submitted_at TEXT,
                payout_tx_hash TEXT NOT NULL DEFAULT '',
                payout_reference TEXT NOT NULL DEFAULT '',
                client_note TEXT NOT NULL DEFAULT '',
                admin_comment TEXT NOT NULL DEFAULT '',
                reject_reason TEXT NOT NULL DEFAULT '',
                terms_version TEXT NOT NULL DEFAULT '',
                accepted_at TEXT NOT NULL DEFAULT '',
                accepted_ip TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT
            );
            """
        )
        old_cols = set(cols)
        shared = [
            "id", "order_number", "public_token", "direction", "asset", "network", "fiat",
            "amount_send", "amount_receive", "google_rate", "customer_rate", "fee_percent",
            "usd_volume", "fee_value_fiat", "quote_expires_at", "status", "telegram_id",
            "customer_name", "contact_telegram", "contact_email", "bank_name",
            "payout_recipient", "payout_details", "deposit_address", "tx_hash", "tx_submitted_at",
            "payout_wallet", "payer_bank", "payer_name", "payment_bank", "payment_recipient",
            "payment_details", "payment_amount", "payment_note", "proof_payer_name",
            "proof_payer_bank", "proof_reference", "proof_note", "proof_file", "proof_submitted_at",
            "payout_tx_hash", "payout_reference", "client_note", "admin_comment", "reject_reason",
            "terms_version", "accepted_at", "accepted_ip", "created_at", "updated_at", "completed_at",
        ]
        insert_cols = [c for c in shared if c in old_cols]
        extra_select = []
        extra_insert = []
        if "receive_asset" in old_cols:
            extra_insert.append("receive_asset")
            extra_select.append("receive_asset")
        if "receive_network" in old_cols:
            extra_insert.append("receive_network")
            extra_select.append("receive_network")
        select_sql = ", ".join(insert_cols + extra_select)
        insert_sql = ", ".join(insert_cols + extra_insert)
        conn.execute(f"INSERT INTO orders_new ({insert_sql}) SELECT {select_sql} FROM orders")
        conn.execute("DROP TABLE orders")
        conn.execute("ALTER TABLE orders_new RENAME TO orders")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_telegram ON orders(telegram_id)")
        conn.execute("PRAGMA foreign_keys = ON")
    elif sql:
        if "receive_asset" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN receive_asset TEXT NOT NULL DEFAULT ''")
        if "receive_network" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN receive_network TEXT NOT NULL DEFAULT ''")

    if _orders_sql(conn):
        conn.execute("UPDATE orders SET asset = 'GRAM' WHERE asset = 'TON'")
        conn.execute("UPDATE orders SET receive_asset = 'GRAM' WHERE receive_asset = 'TON'")
    rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'wallet:TON:%'").fetchall()
    for row in rows:
        new_key = row["key"].replace("wallet:TON:", "wallet:GRAM:", 1)
        if not conn.execute("SELECT 1 FROM settings WHERE key = ?", (new_key,)).fetchone():
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (new_key, row["value"]))
        conn.execute("DELETE FROM settings WHERE key = ?", (row["key"],))


def init_db(admin_login=None, admin_password=None):
    """Создаёт таблицы и первого администратора, если база пустая."""
    login = admin_login or config.DEFAULT_ADMIN_LOGIN
    password = admin_password or config.DEFAULT_ADMIN_PASSWORD
    with db_session() as conn:
        conn.executescript(SCHEMA)
        migrate_db(conn)
        exists = conn.execute("SELECT COUNT(*) AS c FROM admin_users").fetchone()["c"]
        if not exists:
            now = iso()
            conn.execute(
                "INSERT INTO admin_users (login, password_hash, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (login, generate_password_hash(password), now, now),
            )
        if not conn.execute("SELECT 1 FROM settings WHERE key = 'admin_link_code'").fetchone():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('admin_link_code', ?)",
                (secrets.token_urlsafe(12),),
            )


def get_setting(key, default=None, conn=None):
    own = conn is None
    conn = conn or connect()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row is not None else default
    finally:
        if own:
            conn.close()


def set_setting(key, value, conn=None):
    own = conn is None
    conn = conn or connect()
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        if own:
            conn.commit()
    finally:
        if own:
            conn.close()


def get_admin_chat_id(conn=None):
    # Настройка из админки имеет приоритет над ADMIN_TELEGRAM_ID из .env.
    value = str(get_setting("telegram_admin_id", "", conn=conn) or "").strip()
    return value or str(config.ADMIN_TELEGRAM_ID or "").strip()


def is_admin_actor(telegram_id, chat_id=None, conn=None):
    """Админ — привязанный пользователь или чат (в том числе группа)."""
    admin = get_admin_chat_id(conn=conn)
    if not admin:
        return False
    if str(admin).startswith("-"):
        return str(chat_id or "") == str(admin)
    return str(telegram_id or "") == str(admin)


def get_bot_session(telegram_id, conn=None):
    own = conn is None
    conn = conn or connect()
    try:
        row = conn.execute(
            "SELECT state, payload FROM bot_sessions WHERE telegram_id = ?",
            (int(telegram_id),),
        ).fetchone()
        if not row:
            return "", {}
        payload = {}
        try:
            import json
            payload = json.loads(row["payload"] or "{}") or {}
        except (TypeError, ValueError):
            payload = {}
        return row["state"] or "", payload if isinstance(payload, dict) else {}
    finally:
        if own:
            conn.close()


def set_bot_session(telegram_id, state, payload=None, conn=None):
    import json
    own = conn is None
    conn = conn or connect()
    try:
        conn.execute(
            "INSERT INTO bot_sessions (telegram_id, state, payload, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(telegram_id) DO UPDATE SET state = excluded.state, payload = excluded.payload, "
            "updated_at = excluded.updated_at",
            (int(telegram_id), str(state or ""), json.dumps(payload or {}, ensure_ascii=False), iso()),
        )
        if own:
            conn.commit()
    finally:
        if own:
            conn.close()


def clear_bot_session(telegram_id, conn=None):
    own = conn is None
    conn = conn or connect()
    try:
        conn.execute("DELETE FROM bot_sessions WHERE telegram_id = ?", (int(telegram_id),))
        if own:
            conn.commit()
    finally:
        if own:
            conn.close()


def get_admin_link_code(conn=None):
    own = conn is None
    conn = conn or connect()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'admin_link_code'").fetchone()
        if row:
            return row["value"]
        code = secrets.token_urlsafe(12)
        conn.execute("INSERT INTO settings (key, value) VALUES ('admin_link_code', ?)", (code,))
        if own:
            conn.commit()
        return code
    finally:
        if own:
            conn.close()


def rotate_admin_link_code():
    """Выпускает новый код привязки Telegram-админа; старая ссылка перестаёт работать."""
    code = secrets.token_urlsafe(12)
    set_setting("admin_link_code", code)
    return code


def record_event(conn, order_id, status, actor, message):
    conn.execute(
        "INSERT INTO order_events (order_id, status, actor, message, created_at) VALUES (?, ?, ?, ?, ?)",
        (order_id, status, actor, message, iso()),
    )


def format_local(dt_value, tz_offset_hours=3):
    """Серверное время для писем/сообщений: UTC+3 (Москва)."""
    dt = parse_iso(dt_value) if not isinstance(dt_value, datetime) else dt_value
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone(timedelta(hours=tz_offset_hours))).strftime("%d.%m.%Y %H:%M")
