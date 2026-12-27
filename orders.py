# -*- coding: utf-8 -*-
"""Бизнес-логика заявок ShadowEchange: создание, проверка, статусы, оплата."""

import re
import secrets
import sqlite3
import uuid
from datetime import timedelta

import config
import database
import notifications
import runtime_settings
from constants import (
    ACTIVE_STATUSES, CRYPTO, CRYPTO_IN_DIRECTIONS, DIRECTIONS, FIATS, NETWORKS,
    PRE_SUBMIT_STATUSES, STATUSES, STATUS_GROUPS, TX_HINTS, WALLET_HINTS,
    banks_for, explorer_address_url, explorer_tx_url, format_fee_percent,
    validate_tx_hash, validate_wallet,
)
from pricing import PricingError, calculate_quote

TELEGRAM_RE = re.compile(r"^[A-Za-z0-9_]{4,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")


class OrderError(Exception):
    def __init__(self, message, code="invalid", field=None, status_code=422):
        super().__init__(message)
        self.message = message
        self.code = code
        self.field = field
        self.status_code = status_code


# ---------------------------------------------------------------------------
# Мелкие помощники
# ---------------------------------------------------------------------------

def clean(value, max_len=300):
    text = str(value if value is not None else "")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    return text.strip()[:max_len]


def as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    return str(value or "").strip().lower() in ("1", "true", "on", "yes", "да")


def normalize_telegram(value):
    text = clean(value, 120).strip()
    if not text:
        return ""
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
            break
    text = text.lstrip("@").strip("/")
    if not text:
        return ""
    if not TELEGRAM_RE.match(text):
        raise OrderError("Telegram-username: 4–32 символа, латиница, цифры и «_».", "invalid_telegram", "contact_telegram")
    return text


def normalize_email(value):
    text = clean(value, 160).lower()
    if not text:
        return ""
    if not EMAIL_RE.match(text):
        raise OrderError("Проверьте email.", "invalid_email", "contact_email")
    return text


def network_valid(asset, network):
    return asset in CRYPTO and network in CRYPTO[asset]["networks"]


def get_default_wallet(asset, network, conn=None):
    value = clean(database.get_setting(f"wallet:{asset}:{network}", "", conn=conn), 160)
    return value if validate_wallet(network, value) else ""


def set_default_wallet(asset, network, address, conn=None):
    database.set_setting(f"wallet:{asset}:{network}", address, conn=conn)


def _now():
    return database.now_utc()


def _ttl_delta():
    return timedelta(minutes=int(config.QUOTE_TTL_MINUTES))


def _expiry_from(now):
    return database.iso(now + _ttl_delta())


def _is_expired(order, now=None):
    exp = database.parse_iso(order.get("quote_expires_at"))
    if exp is None:
        return False
    return (_now() if now is None else now) >= exp


def sniff_receipt(data):
    if not data:
        return None
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def receipt_abs_path(order):
    if not order or not order.get("proof_file"):
        return None
    base = (database.get_instance_dir() / "uploads").resolve()
    candidate = (base / order["proof_file"]).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate


# ---------------------------------------------------------------------------
# Чтение и представление
# ---------------------------------------------------------------------------

def get_order(order_id):
    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (int(order_id),)).fetchone()
        return dict(row) if row else None


def get_order_by_token(token):
    if not token:
        return None
    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM orders WHERE public_token = ?", (str(token),)).fetchone()
        return dict(row) if row else None


def get_order_by_number(number):
    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM orders WHERE order_number = ?", (str(number),)).fetchone()
        return dict(row) if row else None


def get_events(order_id):
    with database.db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM order_events WHERE order_id = ? ORDER BY id ASC", (int(order_id),)
        ).fetchall()
        return [dict(r) for r in rows]


def decorate_order(order, with_events=False):
    if not order:
        return None
    d = dict(order)
    status = d.get("status", "")
    d["status_info"] = STATUSES.get(status, {"label": status, "short": status, "tone": "muted", "client": ""})
    d["status_label"] = d["status_info"]["label"]
    d["status_short"] = d["status_info"]["short"]
    d["status_tone"] = d["status_info"]["tone"]
    d["direction_info"] = DIRECTIONS.get(d.get("direction"), {})
    d["fiat_info"] = FIATS.get(d.get("fiat"), {})
    d["asset_info"] = CRYPTO.get(d.get("asset"), {})
    d["network_key"] = f"{d.get('asset')}:{d.get('network')}"
    d["network_info"] = NETWORKS.get(d["network_key"], {})
    d["network_label"] = d["asset_info"].get("network_labels", {}).get(d.get("network"), d.get("network") or "")
    receive_asset = d.get("receive_asset") or ""
    receive_network = d.get("receive_network") or ""
    d["receive_asset_info"] = CRYPTO.get(receive_asset, {})
    d["receive_network_label"] = d["receive_asset_info"].get("network_labels", {}).get(receive_network, receive_network)
    if d["direction"] == "swap":
        d["send_code"] = d["asset"]
        d["receive_code"] = receive_asset
        d["send_decimals"] = CRYPTO.get(d["asset"], {}).get("decimals", 6)
        d["receive_decimals"] = CRYPTO.get(receive_asset, {}).get("decimals", 6)
        d["pair_label"] = f"{d['asset']} → {receive_asset}"
    elif d["direction"] == "sell":
        d["send_code"] = d["asset"]
        d["receive_code"] = d["fiat"]
        d["send_decimals"] = CRYPTO.get(d["asset"], {}).get("decimals", 6)
        d["receive_decimals"] = 2
        d["pair_label"] = f"{d['asset']} → {d['fiat']}"
    else:
        d["send_code"] = d["fiat"]
        d["receive_code"] = d["asset"]
        d["send_decimals"] = 2
        d["receive_decimals"] = CRYPTO.get(d["asset"], {}).get("decimals", 6)
        d["pair_label"] = f"{d['fiat']} → {d['asset']}"
    d["is_expired"] = bool(
        status in ("awaiting_tx", "awaiting_fiat_payment") and _is_expired(d)
    )
    d["tx_url"] = explorer_tx_url(d.get("asset"), d.get("network"), d.get("tx_hash"))
    payout_net = receive_network if d["direction"] == "swap" else d.get("network")
    payout_asset = receive_asset if d["direction"] == "swap" else d.get("asset")
    d["payout_tx_url"] = explorer_tx_url(payout_asset, payout_net, d.get("payout_tx_hash"))
    d["wallet_url"] = explorer_address_url(payout_asset, payout_net, d.get("payout_wallet"))
    d["crypto_in"] = d["direction"] in CRYPTO_IN_DIRECTIONS
    d["telegram_linked"] = bool(d.get("telegram_id"))
    d["has_proof_file"] = bool(d.get("proof_file"))
    d["fee_percent_label"] = format_fee_percent(d.get("fee_percent") or runtime_settings.get_fee_percent())
    if d.get("telegram_id"):
        d["telegram_url"] = f"tg://user?id={d['telegram_id']}"
    else:
        d["telegram_url"] = ""
    if with_events:
        d["events"] = get_events(d["id"])
    return d


PUBLIC_FIELDS = (
    "order_number", "public_token", "direction", "asset", "network", "fiat",
    "receive_asset", "receive_network", "receive_network_label", "pair_label",
    "amount_send", "amount_receive", "google_rate", "customer_rate", "fee_percent",
    "fee_value_fiat", "usd_volume", "send_code", "receive_code", "receive_decimals",
    "send_decimals", "quote_expires_at", "is_expired", "status", "status_label",
    "status_short", "status_tone", "customer_name", "contact_telegram",
    "contact_email", "telegram_linked", "bank_name", "payout_recipient",
    "payout_details", "deposit_address", "tx_hash", "tx_submitted_at",
    "payout_wallet", "payer_bank", "payer_name", "payment_bank",
    "payment_recipient", "payment_details", "payment_amount", "payment_note",
    "proof_payer_name", "proof_payer_bank", "proof_reference", "proof_note",
    "proof_submitted_at", "has_proof_file", "payout_tx_hash", "payout_reference",
    "client_note", "reject_reason", "created_at", "updated_at", "completed_at",
    "network_label", "network_key", "tx_url", "payout_tx_url", "wallet_url",
    "telegram_url", "fee_percent_label", "direction_info", "fiat_info",
    "asset_info", "receive_asset_info", "status_info", "network_info", "crypto_in",
)


def public_order(order, with_events=False):
    d = decorate_order(order, with_events=with_events)
    if not d:
        return None
    result = {key: d.get(key) for key in PUBLIC_FIELDS}
    # В публичном ответе не возвращаем event-сообщения с внутренними деталями,
    # только статус и понятный клиенту текст.
    result["status_message"] = d["status_info"].get("client", "")
    if d["is_expired"]:
        result["status_message"] = (
            "Срок фиксации курса истёк. Обновите курс в заявке, чтобы продолжить."
        )
    if with_events:
        result["events"] = [
            {"status": e["status"], "message": e["message"], "created_at": e["created_at"], "actor": e["actor"]}
            for e in d.get("events", [])
        ]
    return result


def public_order_with_events(order):
    d = public_order(order, with_events=False)
    d["events"] = [
        {"status": e["status"], "message": e["message"], "created_at": e["created_at"]}
        for e in get_events(order["id"])
    ]
    return d


# ---------------------------------------------------------------------------
# Создание заявки
# ---------------------------------------------------------------------------

def _new_order_number(conn):
    prefix = config.order_prefix() + "-"
    for _ in range(20):
        number = prefix + secrets.token_hex(3).upper()
        if not conn.execute("SELECT 1 FROM orders WHERE order_number = ?", (number,)).fetchone():
            return number
    return prefix + secrets.token_hex(4).upper()


def create_order(data, snapshot, ip="", base_url="", telegram_id=None, fee_percent=None):
    data = data or {}
    direction = clean(data.get("direction"), 16).lower()
    asset = clean(data.get("asset"), 16).upper()
    fiat = clean(data.get("fiat"), 16).upper()
    network = clean(data.get("network"), 24)
    receive_asset = clean(data.get("receive_asset"), 16).upper()
    receive_network = clean(data.get("receive_network"), 24)

    if direction not in DIRECTIONS:
        raise OrderError("Выберите направление обмена", "invalid_direction", "direction")
    if asset not in CRYPTO:
        raise OrderError("Выберите криптовалюту из списка", "invalid_asset", "asset")
    if direction != "swap" and fiat not in FIATS:
        raise OrderError("Выберите валюту из списка", "invalid_fiat", "fiat")
    if not network_valid(asset, network):
        raise OrderError("Выберите сеть перевода для выбранной криптовалюты", "invalid_network", "network")
    if direction == "swap":
        if receive_asset not in CRYPTO:
            raise OrderError("Выберите криптовалюту получения", "invalid_receive_asset", "receive_asset")
        if receive_asset == asset:
            raise OrderError("Для обмена выберите две разные криптовалюты", "same_asset", "receive_asset")
        if not receive_network:
            receive_network = CRYPTO[receive_asset]["networks"][0]
        if not network_valid(receive_asset, receive_network):
            raise OrderError("Выберите сеть получения", "invalid_receive_network", "receive_network")
        fiat = ""
    else:
        receive_asset = ""
        receive_network = ""

    for key, message in (
        ("accept_terms", "Необходимо принять Условия обмена."),
        ("accept_rules", "Необходимо принять Правила обмена."),
    ):
        if not as_bool(data.get(key)):
            raise OrderError(message, "terms_required", key)

    customer_name = clean(data.get("customer_name"), 80)
    if not customer_name:
        customer_name = "Клиент"
    elif len(customer_name) < 2:
        raise OrderError("Укажите имя (минимум 2 символа).", "invalid_name", "customer_name")
    contact_telegram = normalize_telegram(data.get("contact_telegram"))
    contact_email = normalize_email(data.get("contact_email"))

    try:
        quote = calculate_quote(
            direction, asset, fiat, data.get("amount"), snapshot,
            fee_percent=runtime_settings.get_fee_percent() if fee_percent is None else fee_percent,
            receive_asset=receive_asset,
        )
    except PricingError as exc:
        raise OrderError(exc.message, exc.code, exc.field)

    fields = {
        "bank_name": "", "payout_recipient": "", "payout_details": "",
        "payout_wallet": "", "payer_bank": "", "payer_name": "",
    }
    if direction == "sell":
        fields["bank_name"] = clean(data.get("bank_name"), 80)
        if fields["bank_name"] not in banks_for(fiat):
            raise OrderError("Выберите банк для получения фиата из списка.", "invalid_bank", "bank_name")
        fields["payout_recipient"] = clean(data.get("payout_recipient"), 120)
        if len(fields["payout_recipient"]) < 2:
            raise OrderError("Укажите ФИО получателя выплаты.", "invalid_recipient", "payout_recipient")
        fields["payout_details"] = clean(data.get("payout_details"), 200)
        if len(fields["payout_details"]) < 4:
            raise OrderError("Укажите реквизиты для получения фиата: карту, счёт или телефон.", "invalid_details", "payout_details")
        if not re.search(r"\d", fields["payout_details"]):
            raise OrderError("В реквизитах должен быть номер карты, счёта или телефона.", "invalid_details", "payout_details")
    elif direction == "swap":
        fields["payout_wallet"] = clean(data.get("payout_wallet"), 140)
        if not validate_wallet(receive_network, fields["payout_wallet"]):
            raise OrderError(
                f"Проверьте адрес кошелька. {WALLET_HINTS.get(receive_network, '')}",
                "invalid_wallet", "payout_wallet",
            )
    else:
        fields["payout_wallet"] = clean(data.get("payout_wallet"), 140)
        if not validate_wallet(network, fields["payout_wallet"]):
            raise OrderError(f"Проверьте адрес кошелька. {WALLET_HINTS.get(network, '')}", "invalid_wallet", "payout_wallet")
        fields["payer_bank"] = clean(data.get("payer_bank"), 80)
        if fields["payer_bank"] and fields["payer_bank"] not in banks_for(fiat):
            raise OrderError("Выберите банк, из которого будете оплачивать.", "invalid_bank", "payer_bank")
        fields["payer_name"] = clean(data.get("payer_name"), 120)
        if fields["payer_name"] and len(fields["payer_name"]) < 2:
            raise OrderError("Укажите ФИО плательщика.", "invalid_payer", "payer_name")

    now = _now()
    expires_at = _expiry_from(now)
    accepted_at = database.iso(now)
    ip_clean = clean(ip, 64)

    for attempt in range(3):
        try:
            with database.db_session() as conn:
                order_number = _new_order_number(conn)
                public_token = secrets.token_urlsafe(18)
                crypto_in = direction in CRYPTO_IN_DIRECTIONS
                deposit_address = get_default_wallet(asset, network, conn=conn) if crypto_in else ""
                if crypto_in:
                    status = "awaiting_tx" if deposit_address else "awaiting_address"
                else:
                    status = "awaiting_requisites"

                cur = conn.execute(
                    """INSERT INTO orders (
                        order_number, public_token, direction, asset, network, fiat,
                        receive_asset, receive_network,
                        amount_send, amount_receive, google_rate, customer_rate, fee_percent,
                        usd_volume, fee_value_fiat, quote_expires_at, status, telegram_id,
                        customer_name, contact_telegram, contact_email,
                        bank_name, payout_recipient, payout_details, deposit_address,
                        payout_wallet, payer_bank, payer_name,
                        payment_amount, terms_version, accepted_at, accepted_ip,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        order_number, public_token, direction, asset, network, fiat,
                        receive_asset, receive_network,
                        quote["amount_send"], quote["amount_receive"], quote["google_rate"],
                        quote["customer_rate"], quote["fee_percent"], quote["usd_volume"],
                        quote["fee_value_fiat"], expires_at, status, telegram_id,
                        customer_name, contact_telegram, contact_email,
                        fields["bank_name"], fields["payout_recipient"], fields["payout_details"],
                        deposit_address, fields["payout_wallet"], fields["payer_bank"], fields["payer_name"],
                        quote["amount_send"] if direction == "buy" else "",
                        config.TERMS_VERSION, accepted_at, ip_clean,
                        accepted_at, accepted_at,
                    ),
                )
                order_id = cur.lastrowid
                if status == "awaiting_address":
                    message = "Заявка создана. Ожидаем назначение адреса администратором."
                elif status == "awaiting_requisites":
                    message = "Заявка создана. Ожидаем реквизиты для оплаты от администратора."
                else:
                    message = f"Заявка создана. Курс зафиксирован на {config.minutes_label(config.QUOTE_TTL_MINUTES)}."
                database.record_event(conn, order_id, status, "client", message)
            break
        except sqlite3.IntegrityError:
            if attempt == 2:
                raise OrderError("Не удалось создать заявку, попробуйте ещё раз.", "db_error", None, 500)

    order = decorate_order(get_order(order_id))
    notifications.notify_admin_new_order(order, base_url)
    return order


# ---------------------------------------------------------------------------
# Действия клиента
# ---------------------------------------------------------------------------

def _load_for_update(conn, token):
    row = conn.execute("SELECT * FROM orders WHERE public_token = ?", (str(token or ""),)).fetchone()
    if not row:
        raise OrderError("Заявка не найдена.", "not_found", None, 404)
    return dict(row)


def refresh_quote(token, snapshot, base_url="", fee_percent=None):
    fee = runtime_settings.get_fee_percent() if fee_percent is None else fee_percent
    with database.db_session() as conn:
        order = _load_for_update(conn, token)
        if order["status"] not in PRE_SUBMIT_STATUSES:
            raise OrderError("Курс можно обновить только до отправки средств.", "invalid_status", None, 409)
        try:
            quote = calculate_quote(
                order["direction"], order["asset"], order["fiat"],
                order["amount_send"], snapshot, fee_percent=fee,
                receive_asset=order.get("receive_asset") or "",
            )
        except PricingError as exc:
            raise OrderError(exc.message, exc.code, exc.field)
        now = _now()
        expires_at = _expiry_from(now)
        conn.execute(
            """UPDATE orders SET amount_receive = ?, google_rate = ?, customer_rate = ?,
               fee_percent = ?, fee_value_fiat = ?, usd_volume = ?, quote_expires_at = ?,
               payment_amount = CASE WHEN direction = 'buy' THEN ? ELSE payment_amount END,
               updated_at = ? WHERE id = ?""",
            (quote["amount_receive"], quote["google_rate"], quote["customer_rate"],
             quote["fee_percent"], quote["fee_value_fiat"], quote["usd_volume"], expires_at,
             quote["amount_send"], database.iso(now), order["id"]),
        )
        database.record_event(
            conn, order["id"], order["status"], "client",
            f"Курс обновлён. Зафиксирован до {database.iso(now + _ttl_delta())[11:16]} UTC.",
        )
    return decorate_order(get_order(order["id"]))


def submit_tx(token, tx_hash, base_url=""):
    tx_hash = clean(tx_hash, 160)
    with database.db_session() as conn:
        order = _load_for_update(conn, token)
        if order["direction"] not in CRYPTO_IN_DIRECTIONS:
            raise OrderError("Эта заявка не предполагает перевод криптовалюты.", "invalid_direction", None, 409)
        if order["status"] == "awaiting_address":
            raise OrderError("Адрес для перевода ещё не назначен администратором.", "address_not_set", None, 409)
        if order["status"] != "awaiting_tx":
            raise OrderError("Заявка уже не ожидает хэш транзакции. Обновите страницу.", "invalid_status", None, 409)
        if _is_expired(order):
            raise OrderError("Срок фиксации курса истёк. Обновите курс и отправьте хэш снова.", "quote_expired", "quote", 409)
        if not validate_tx_hash(order["network"], tx_hash):
            raise OrderError("Проверьте хэш транзакции. " + TX_HINTS.get(order["network"], ""), "invalid_tx_hash", "tx_hash")
        now = _now()
        conn.execute(
            "UPDATE orders SET tx_hash = ?, tx_submitted_at = ?, status = 'under_review', updated_at = ? WHERE id = ?",
            (tx_hash, database.iso(now), database.iso(now), order["id"]),
        )
        database.record_event(
            conn, order["id"], "under_review", "client",
            "Клиент отправил хэш транзакции. Ожидает проверки администратором.",
        )
    order = decorate_order(get_order(order["id"]))
    notifications.notify_admin_tx_submitted(order, base_url)
    return order


def submit_proof(token, form, receipt_data=None, receipt_filename="", base_url=""):
    """Подтверждение оплаты фиата для заявки «купить криптовалюту»."""
    try:
        payer_name = clean(form.get("proof_payer_name"), 120)
        payer_bank = clean(form.get("proof_payer_bank"), 80)
        reference = clean(form.get("proof_reference"), 120)
        note = clean(form.get("proof_note"), 500)

        with database.db_session() as conn:
            order = _load_for_update(conn, token)
            if order["direction"] != "buy":
                raise OrderError("Эта заявка не предполагает оплату фиата.", "invalid_direction", None, 409)
            if order["status"] == "awaiting_requisites":
                raise OrderError("Реквизиты для оплаты ещё не готовы. Дождитесь их появления в заявке.", "requisites_not_ready", None, 409)
            if order["status"] != "awaiting_fiat_payment":
                raise OrderError("Заявка уже не ожидает подтверждения оплаты. Обновите страницу.", "invalid_status", None, 409)
            if _is_expired(order):
                raise OrderError("Срок фиксации курса истёк. Обновите курс и отправьте подтверждение снова.", "quote_expired", "quote", 409)
            if len(payer_name) < 2:
                raise OrderError("Укажите ФИО плательщика.", "invalid_payer", "proof_payer_name")
            if payer_bank not in banks_for(order["fiat"]):
                raise OrderError("Выберите банк, из которого был платёж.", "invalid_bank", "proof_payer_bank")
            if len(reference) < 3:
                raise OrderError("Укажите номер операции, чека или референс платежа.", "invalid_reference", "proof_reference")
            if not receipt_data:
                raise OrderError("Прикрепите чек или квитанцию об оплате (PDF, JPG, PNG или WEBP).", "receipt_required", "receipt")
            ext = sniff_receipt(receipt_data)
            if not ext:
                raise OrderError("Чек должен быть файлом PDF, JPG, PNG или WEBP.", "invalid_receipt", "receipt")
            if len(receipt_data) > config.MAX_RECEIPT_MB * 1024 * 1024:
                raise OrderError(f"Размер чека не должен превышать {config.MAX_RECEIPT_MB} МБ.", "receipt_too_large", "receipt")

            uploads = database.get_instance_dir() / "uploads" / "receipts"
            uploads.mkdir(parents=True, exist_ok=True)
            stored_name = f"{uuid.uuid4().hex}.{ext}"
            stored_path = uploads / stored_name
            stored_path.write_bytes(receipt_data)

            now = _now()
            try:
                conn.execute(
                    """UPDATE orders SET proof_payer_name = ?, proof_payer_bank = ?, proof_reference = ?,
                       proof_note = ?, proof_file = ?, proof_submitted_at = ?, status = 'under_review',
                       updated_at = ? WHERE id = ?""",
                    (payer_name, payer_bank, reference, note, f"receipts/{stored_name}",
                     database.iso(now), database.iso(now), order["id"]),
                )
                database.record_event(
                    conn, order["id"], "under_review", "client",
                    "Клиент подтвердил оплату фиата и прикрепил чек. Ожидает проверки администратором.",
                )
            except Exception:
                try:
                    stored_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
    except OrderError:
        raise
    except OSError:
        raise OrderError("Не удалось сохранить чек. Попробуйте ещё раз.", "upload_failed", "receipt", 500)

    order = decorate_order(get_order(order["id"]))
    notifications.notify_admin_proof_submitted(order, base_url)
    return order


def cancel_by_token(token, base_url=""):
    with database.db_session() as conn:
        order = _load_for_update(conn, token)
        if order["status"] not in PRE_SUBMIT_STATUSES:
            raise OrderError("Заявку нельзя отменить после отправки средств на проверку. Свяжитесь с поддержкой.", "invalid_status", None, 409)
        now = _now()
        conn.execute(
            "UPDATE orders SET status = 'cancelled', client_note = ?, updated_at = ? WHERE id = ?",
            ("Заявка отменена клиентом до отправки средств.", database.iso(now), order["id"]),
        )
        database.record_event(conn, order["id"], "cancelled", "client", "Клиент отменил заявку.")
    order = decorate_order(get_order(order["id"]))
    notifications.notify_admin_cancelled(order, base_url)
    return order


def link_order_to_telegram(token, telegram_id):
    try:
        tg_id = int(telegram_id)
    except (TypeError, ValueError):
        raise OrderError("Некорректный Telegram ID.", "invalid_telegram", None, 400)
    with database.db_session() as conn:
        order = _load_for_update(conn, token)
        existing = order.get("telegram_id")
        if existing and int(existing) != tg_id:
            raise OrderError("Заявка уже привязана к другому Telegram-аккаунту.", "already_linked", None, 409)
        if not existing:
            conn.execute("UPDATE orders SET telegram_id = ?, updated_at = ? WHERE id = ?",
                         (tg_id, database.iso(), order["id"]))
            database.record_event(conn, order["id"], order["status"], "system",
                                  "Telegram-аккаунт привязан для уведомлений.")
    return decorate_order(get_order(order["id"]))


# ---------------------------------------------------------------------------
# Действия администратора
# ---------------------------------------------------------------------------

def _require_status(order, allowed, message=None):
    if order["status"] not in allowed:
        raise OrderError(
            message or "Действие недоступно для текущего статуса заявки.",
            "invalid_status", None, 409,
        )


def admin_set_address(order_id, address, save_default=False, note="", base_url=""):
    address = clean(address, 160)
    note = clean(note, 500)
    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (int(order_id),)).fetchone()
        if not row:
            raise OrderError("Заявка не найдена.", "not_found", None, 404)
        order = dict(row)
        if order["direction"] not in CRYPTO_IN_DIRECTIONS:
            raise OrderError("Адрес приёма задаётся только для заявок с переводом криптовалюты.", "invalid_direction", None, 409)
        _require_status(order, ("awaiting_address", "awaiting_tx"),
                        "Адрес можно изменить только до отправки клиентом хэша транзакции.")
        if not validate_wallet(order["network"], address):
            raise OrderError(f"Некорректный адрес для сети {order['network']}. {WALLET_HINTS.get(order['network'], '')}",
                             "invalid_address", "deposit_address")
        was_waiting = order["status"] == "awaiting_address"
        address_changed = bool(order.get("deposit_address")) and order["deposit_address"] != address
        now = _now()
        expires_at = _expiry_from(now) if (was_waiting or address_changed) else order["quote_expires_at"]
        client_note = note or (
            "Адрес для перевода назначен. Отправьте криптовалюту и прикрепите хэш транзакции."
            if was_waiting else
            "Адрес для перевода обновлён администратором. Используйте адрес из этой заявки."
            if address_changed else order.get("client_note", "")
        )
        conn.execute(
            """UPDATE orders SET deposit_address = ?, status = 'awaiting_tx', quote_expires_at = ?,
               client_note = ?, updated_at = ? WHERE id = ?""",
            (address, expires_at, client_note, database.iso(now), order["id"]),
        )
        # Если для пары ещё нет адреса по умолчанию, первый назначенный адрес
        # автоматически становится адресом по умолчанию для будущих заявок.
        if save_default or not get_default_wallet(order["asset"], order["network"], conn=conn):
            set_default_wallet(order["asset"], order["network"], address, conn=conn)
        message = "Администратор назначил адрес для перевода криптовалюты." if not address_changed else \
            "Администратор обновил адрес для перевода криптовалюты."
        database.record_event(conn, order["id"], "awaiting_tx", "admin", message)
    order = decorate_order(get_order(order["id"]))
    notifications.notify_user_status(order, "awaiting_tx", note=client_note, base_url=base_url)
    return order


def admin_set_requisites(order_id, data, base_url=""):
    data = data or {}
    bank = clean(data.get("payment_bank"), 100)
    recipient = clean(data.get("payment_recipient"), 120)
    details = clean(data.get("payment_details"), 300)
    note = clean(data.get("payment_note"), 500)
    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (int(order_id),)).fetchone()
        if not row:
            raise OrderError("Заявка не найдена.", "not_found", None, 404)
        order = dict(row)
        if order["direction"] != "buy":
            raise OrderError("Реквизиты для оплаты фиата задаются только для заявок «купить криптовалюту».", "invalid_direction", None, 409)
        _require_status(order, ("awaiting_requisites", "awaiting_fiat_payment"),
                        "Реквизиты можно изменить только до подтверждения оплаты клиентом.")
        if len(bank) < 2:
            raise OrderError("Укажите банк получателя платежа.", "invalid_bank", "payment_bank")
        if len(recipient) < 2:
            raise OrderError("Укажите получателя платежа (ФИО или название).", "invalid_recipient", "payment_recipient")
        if len(details) < 4:
            raise OrderError("Укажите реквизиты: номер карты/счёта, телефон или ссылку.", "invalid_details", "payment_details")
        now = _now()
        payment_amount = order["amount_send"]
        client_note = note or "Реквизиты для оплаты готовы. Оплатите указанную сумму и прикрепите чек."
        conn.execute(
            """UPDATE orders SET payment_bank = ?, payment_recipient = ?, payment_details = ?,
               payment_note = ?, payment_amount = ?, status = 'awaiting_fiat_payment',
               quote_expires_at = ?, client_note = ?, updated_at = ? WHERE id = ?""",
            (bank, recipient, details, note, payment_amount, _expiry_from(now),
             client_note, database.iso(now), order["id"]),
        )
        database.record_event(
            conn, order["id"], "awaiting_fiat_payment", "admin",
            "Администратор выдал реквизиты для оплаты фиата. Срок фиксации курса продлён.",
        )
    order = decorate_order(get_order(order["id"]))
    notifications.notify_user_status(order, "awaiting_fiat_payment", note=order["client_note"], base_url=base_url)
    return order


def admin_transition(order_id, action, note="", payout_reference="", payout_tx_hash="", base_url=""):
    note = clean(note, 500)
    payout_reference = clean(payout_reference, 160)
    payout_tx_hash = clean(payout_tx_hash, 160)
    now = _now()
    user_event = None

    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (int(order_id),)).fetchone()
        if not row:
            raise OrderError("Заявка не найдена.", "not_found", None, 404)
        order = dict(row)

        if action == "confirm_receipt":
            _require_status(order, ("under_review",), "Подтвердить получение можно только для заявки на проверке.")
            new_status = "processing"
            if order["direction"] == "sell":
                default_note = "Средства получены и подтверждены. Готовим выплату фиата."
            elif order["direction"] == "swap":
                default_note = "Поступление подтверждено. Отправляем криптовалюту на ваш кошелёк."
            else:
                default_note = "Оплата получена и подтверждена. Отправляем криптовалюту на ваш кошелёк."
            client_note = note or default_note
            conn.execute(
                "UPDATE orders SET status = ?, client_note = ?, updated_at = ? WHERE id = ?",
                (new_status, client_note, database.iso(now), order["id"]),
            )
            database.record_event(conn, order["id"], new_status, "admin",
                                  "Администратор подтвердил поступление средств. Выплата в работе.")
            user_event = "processing"

        elif action == "complete":
            _require_status(order, ("processing",), "Завершить можно только заявку, находящуюся в работе.")
            if order["direction"] == "sell":
                if len(payout_reference) < 3:
                    raise OrderError("Укажите референс или номер выплаты фиата (минимум 3 символа).",
                                     "payout_reference_required", "payout_reference")
                conn.execute(
                    "UPDATE orders SET payout_reference = ? WHERE id = ?", (payout_reference, order["id"])
                )
            else:
                payout_network = order.get("receive_network") if order["direction"] == "swap" else order["network"]
                if not validate_tx_hash(payout_network, payout_tx_hash):
                    raise OrderError("Укажите корректный хэш транзакции выплаты криптовалюты. " + TX_HINTS.get(payout_network, ""),
                                     "invalid_payout_tx", "payout_tx_hash")
                conn.execute(
                    "UPDATE orders SET payout_tx_hash = ? WHERE id = ?", (payout_tx_hash, order["id"])
                )
            new_status = "completed"
            client_note = note or "Заявка завершена. Выплата выполнена."
            conn.execute(
                "UPDATE orders SET status = ?, client_note = ?, completed_at = ?, updated_at = ? WHERE id = ?",
                (new_status, client_note, database.iso(now), database.iso(now), order["id"]),
            )
            database.record_event(conn, order["id"], new_status, "admin",
                                  "Заявка завершена. Выплата подтверждена администратором.")
            user_event = "completed"

        elif action == "reject":
            _require_status(order, ACTIVE_STATUSES, "Эту заявку уже нельзя отклонить.")
            if len(note) < 3:
                raise OrderError("Укажите причину отклонения (минимум 3 символа).", "reason_required", "note")
            new_status = "rejected"
            client_note = note
            conn.execute(
                "UPDATE orders SET status = ?, reject_reason = ?, client_note = ?, updated_at = ? WHERE id = ?",
                (new_status, note, client_note, database.iso(now), order["id"]),
            )
            database.record_event(conn, order["id"], new_status, "admin", f"Заявка отклонена. Причина: {note}")
            user_event = "rejected"

        elif action == "cancel":
            _require_status(order, PRE_SUBMIT_STATUSES,
                            "Отменить можно только заявку до отправки клиентом средств. После проверки используйте отклонение.")
            new_status = "cancelled"
            client_note = note or "Заявка отменена администратором."
            conn.execute(
                "UPDATE orders SET status = ?, client_note = ?, updated_at = ? WHERE id = ?",
                (new_status, client_note, database.iso(now), order["id"]),
            )
            database.record_event(conn, order["id"], new_status, "admin", f"Заявка отменена администратором. {client_note}")
            user_event = "cancelled"

        else:
            raise OrderError("Неизвестное действие.", "invalid_action", None, 400)

    order = decorate_order(get_order(order["id"]))
    if user_event:
        notifications.notify_user_status(order, user_event, note=order.get("client_note", ""), base_url=base_url)
    return order


def admin_update_internal_note(order_id, comment):
    comment = clean(comment, 2000)
    with database.db_session() as conn:
        row = conn.execute("SELECT id FROM orders WHERE id = ?", (int(order_id),)).fetchone()
        if not row:
            raise OrderError("Заявка не найдена.", "not_found", None, 404)
        conn.execute("UPDATE orders SET admin_comment = ? WHERE id = ?", (comment, int(order_id)))
    return get_order(order_id)


# ---------------------------------------------------------------------------
# Списки и статистика
# ---------------------------------------------------------------------------

def get_orders_by_tokens(tokens, limit=30):
    tokens = [str(t) for t in (tokens or []) if t]
    if not tokens:
        return []
    tokens = tokens[-limit:]
    placeholders = ",".join("?" for _ in tokens)
    with database.db_session() as conn:
        rows = conn.execute(
            f"SELECT * FROM orders WHERE public_token IN ({placeholders})", tokens
        ).fetchall()
    by_token = {row["public_token"]: dict(row) for row in rows}
    return [by_token[t] for t in reversed(tokens) if t in by_token]


def get_orders_for_telegram(telegram_id, limit=30):
    try:
        tg_id = int(telegram_id)
    except (TypeError, ValueError):
        return []
    with database.db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE telegram_id = ? ORDER BY id DESC LIMIT ?",
            (tg_id, int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def _escape_like(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def query_admin_orders(group="", q="", limit=25, offset=0):
    where, params = [], []
    if group and group in STATUS_GROUPS:
        statuses = STATUS_GROUPS[group]["statuses"]
        where.append("status IN (" + ",".join("?" for _ in statuses) + ")")
        params.extend(statuses)
    q = clean(q, 80)
    if q:
        like = f"%{_escape_like(q)}%"
        where.append(
            "(order_number LIKE ? ESCAPE '\\' OR customer_name LIKE ? ESCAPE '\\' "
            "OR contact_telegram LIKE ? ESCAPE '\\' OR contact_email LIKE ? ESCAPE '\\' "
            "OR bank_name LIKE ? ESCAPE '\\' OR tx_hash LIKE ? ESCAPE '\\')"
        )
        params.extend([like] * 6)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    with database.db_session() as conn:
        total = conn.execute("SELECT COUNT(*) AS c FROM orders" + where_sql, params).fetchone()["c"]
        rows = conn.execute(
            "SELECT * FROM orders" + where_sql + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            params + [int(limit), int(offset)],
        ).fetchall()
    return [decorate_order(dict(r)) for r in rows], int(total)


def admin_stats():
    with database.db_session() as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS c FROM orders GROUP BY status").fetchall()
        counts = {row["status"]: row["c"] for row in rows}
        total = sum(counts.values())
        usd = conn.execute(
            "SELECT COALESCE(SUM(CAST(usd_volume AS REAL)), 0) AS s FROM orders WHERE status = 'completed'"
        ).fetchone()["s"]
        today = _now().replace(hour=0, minute=0, second=0, microsecond=0)
        created_today = conn.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE created_at >= ?", (database.iso(today),)
        ).fetchone()["c"]
        completed_today = conn.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE status = 'completed' AND completed_at >= ?",
            (database.iso(today),),
        ).fetchone()["c"]
    attention = sum(counts.get(s, 0) for s in ("awaiting_address", "awaiting_requisites", "under_review"))
    waiting = sum(counts.get(s, 0) for s in ("awaiting_tx", "awaiting_fiat_payment"))
    return {
        "counts": counts,
        "total": total,
        "attention": attention,
        "waiting": waiting,
        "processing": counts.get("processing", 0),
        "completed": counts.get("completed", 0),
        "closed": counts.get("rejected", 0) + counts.get("cancelled", 0),
        "completed_usd": usd,
        "created_today": created_today,
        "completed_today": completed_today,
    }


def recent_admin_orders(limit=8):
    with database.db_session() as conn:
        rows = conn.execute("SELECT * FROM orders ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [decorate_order(dict(r)) for r in rows]


def recent_events(limit=20):
    with database.db_session() as conn:
        rows = conn.execute(
            """SELECT e.id, e.order_id, e.status, e.actor, e.message, e.created_at, o.order_number
               FROM order_events e
               JOIN orders o ON o.id = e.order_id
               ORDER BY e.id DESC LIMIT ?""",
            (int(limit),),
        ).fetchall()
    return [dict(r) for r in rows]


def recent_notifications(limit=15):
    with database.db_session() as conn:
        rows = conn.execute(
            "SELECT id, chat_id, status, attempts, error, created_at, sent_at, text "
            "FROM notifications ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [dict(r) for r in rows]


def get_order_by_number(order_number):
    number = clean(order_number, 32).upper()
    if not number:
        return None
    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM orders WHERE order_number = ?", (number,)).fetchone()
    return dict(row) if row else None


def missing_wallet_settings():
    missing = []
    for key, info in NETWORKS.items():
        if not get_default_wallet(info["asset"], info["network"]):
            missing.append(info)
    return missing
