# -*- coding: utf-8 -*-
"""Уведомления ShadowEchange: очередь для Telegram-бота и лента для админки."""

import html
import json
import logging
import time

import config
import database
from constants import STATUSES, NETWORKS
from pricing import format_amount, format_plain, format_rate

log = logging.getLogger(__name__)

MAX_MESSAGE_LEN = 3900


def esc(value):
    return html.escape(str(value if value is not None else ""), quote=False)


def _clean_base(base_url):
    base = (base_url or "").strip().rstrip("/")
    if base.startswith("http://") or base.startswith("https://"):
        return base
    return ""


def get_base_url(fallback=""):
    return config.APP_BASE_URL or config.WEBAPP_URL or _clean_base(fallback)


def admin_order_url(order, base_url=""):
    base = _clean_base(base_url)
    return f"{base}/admin/orders/{order['id']}" if base else ""


def public_order_url(order, base_url=""):
    base = _clean_base(base_url)
    return f"{base}/order/{order['public_token']}" if base else ""


def user_button(text, url):
    return {"inline_keyboard": [[{"text": text, "url": url}]]} if url else None


def admin_order_keyboard(order, extra_rows=None):
    """Кнопки управления сделкой прямо в чате администратора."""
    from constants import ACTIVE_STATUSES, PRE_SUBMIT_STATUSES

    oid = int(order["id"])
    status = order.get("status") or ""
    rows = [[{"text": "📋 Карточка сделки", "callback_data": f"ao:{oid}"}]]
    if status == "awaiting_address":
        rows.append([{"text": "📍 Назначить адрес", "callback_data": f"aa:{oid}"}])
    elif status == "awaiting_tx" and order.get("direction") in ("sell", "swap"):
        rows.append([{"text": "📍 Изменить адрес", "callback_data": f"aa:{oid}"}])
    elif status == "awaiting_requisites":
        rows.append([{"text": "💳 Выдать реквизиты", "callback_data": f"ar:{oid}"}])
    elif status == "awaiting_fiat_payment":
        rows.append([{"text": "💳 Изменить реквизиты", "callback_data": f"ar:{oid}"}])
    elif status == "under_review":
        rows.append([{"text": "✅ Подтвердить получение", "callback_data": f"ac:{oid}"}])
        if order.get("proof_file"):
            rows.append([{"text": "🧾 Показать чек", "callback_data": f"ap:{oid}"}])
    elif status == "processing":
        rows.append([{"text": "🏁 Завершить сделку", "callback_data": f"af:{oid}"}])
    action_row = []
    if status in ACTIVE_STATUSES:
        action_row.append({"text": "❌ Отклонить", "callback_data": f"aj:{oid}"})
    if status in PRE_SUBMIT_STATUSES:
        action_row.append({"text": "✖️ Отменить", "callback_data": f"ax:{oid}"})
    if action_row:
        rows.append(action_row)
    rows.append([
        {"text": "📜 Лог сделки", "callback_data": f"ae:{oid}"},
        {"text": "📝 Заметка", "callback_data": f"an:{oid}"},
    ])
    if extra_rows:
        rows.extend(extra_rows)
    return {"inline_keyboard": rows}


def admin_home_keyboard():
    return {"inline_keyboard": [
        [
            {"text": "⚠️ Внимание", "callback_data": "al:attention:0"},
            {"text": "⏳ Ждут клиента", "callback_data": "al:waiting:0"},
        ],
        [
            {"text": "🔧 В работе", "callback_data": "al:processing:0"},
            {"text": "📦 Все сделки", "callback_data": "al:all:0"},
        ],
        [
            {"text": "📜 Логи", "callback_data": "lg"},
            {"text": "🔎 Поиск", "callback_data": "as"},
        ],
        [
            {"text": "⚙️ Настройки", "callback_data": "st"},
            {"text": "📈 Курсы", "callback_data": "rt"},
        ],
        [
            {"text": "💬 Поддержка", "callback_data": "sp"},
        ],
    ]}


def _truncate(text, limit=MAX_MESSAGE_LEN):
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _feed_path():
    return database.get_instance_dir() / "admin_feed.jsonl"


def _append_feed(record):
    try:
        with open(_feed_path(), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        log.warning("Не удалось записать admin_feed: %s", exc)


def enqueue(chat_id, text, reply_markup=None, conn=None):
    chat_id = str(chat_id or "").strip()
    if not chat_id:
        return None
    markup_json = json.dumps(reply_markup, ensure_ascii=False) if reply_markup else ""
    now = database.iso()
    if conn is not None:
        cur = conn.execute(
            "INSERT INTO notifications (chat_id, text, reply_markup, created_at) VALUES (?, ?, ?, ?)",
            (chat_id, _truncate(text), markup_json, now),
        )
        return cur.lastrowid
    with database.db_session() as c:
        cur = c.execute(
            "INSERT INTO notifications (chat_id, text, reply_markup, created_at) VALUES (?, ?, ?, ?)",
            (chat_id, _truncate(text), markup_json, now),
        )
        return cur.lastrowid


def enqueue_admin(text, reply_markup=None, base_url=""):
    """Ставит сообщение админу в Telegram и всегда пишет копию в admin_feed.jsonl."""
    text = _truncate(text)
    _append_feed({
        "created_at": database.iso(),
        "chat_id": database.get_admin_chat_id(),
        "text": text,
        "has_button": bool(reply_markup),
        "base_url": base_url,
    })
    chat_id = database.get_admin_chat_id()
    if not chat_id:
        return None
    return enqueue(chat_id, text, reply_markup)


# ---------------------------------------------------------------------------
# Тексты для администратора
# ---------------------------------------------------------------------------

def _pair_title(order):
    asset = order["asset"]
    net = order["network"]
    if order["direction"] == "swap":
        return f"{asset} · {net} → {order.get('receive_asset') or ''} · {order.get('receive_network') or ''}"
    return f"{asset} · {net} → {order['fiat']}" if order["direction"] == "sell" else f"{order['fiat']} → {asset} · {net}"


def _admin_footer(order, base_url):
    url = admin_order_url(order, base_url)
    return f"\n\n🔗 <a href=\"{esc(url)}\">Открыть заявку в админке</a>" if url else ""


def admin_new_order_text(order, base_url=""):
    d = order["direction"]
    lines = [
        f"🆕 <b>Новая заявка {esc(order['order_number'])}</b>",
        f"Направление: <b>{'Клиент продаёт криптовалюту → фиат' if d == 'sell' else ('Клиент покупает криптовалюту за фиат' if d == 'buy' else 'Обмен криптовалюты')}</b>",
        f"Пара: <b>{esc(_pair_title(order))}</b>",
        "",
        f"Клиент отправляет: <b>{esc(format_amount(order['amount_send'], order.get('send_code') or (order['asset'] if d != 'buy' else order['fiat'])))}</b>",
        f"Клиент получает: <b>{esc(format_amount(order['amount_receive'], order.get('receive_code') or (order['fiat'] if d == 'sell' else (order.get('receive_asset') or order['asset']))))}</b>",
        f"Курс: {esc(format_rate(order['customer_rate'], order['asset'], order['fiat'] or order.get('receive_asset') or ''))}",
        "",
        f"👤 Клиент: <b>{esc(order['customer_name'])}</b>",
    ]
    contacts = []
    if order.get("contact_telegram"):
        contacts.append("@" + str(order["contact_telegram"]).lstrip("@"))
    if order.get("contact_email"):
        contacts.append(str(order["contact_email"]))
    if order.get("telegram_id"):
        contacts.append(f"Telegram ID {order['telegram_id']}")
    lines.append("Контакты: " + esc(" · ".join(contacts) if contacts else "не указаны"))
    if d in ("sell", "swap"):
        if d == "sell":
            lines += [
                "",
                "🏦 <b>Выплата фиата:</b>",
                f"Банк: {esc(order.get('bank_name') or '—')}",
                f"Получатель: {esc(order.get('payout_recipient') or '—')}",
                f"Реквизиты: <code>{esc(order.get('payout_details') or '—')}</code>",
            ]
        else:
            lines += [
                "",
                "🔁 <b>Обмен криптовалюты:</b>",
                f"Кошелёк получателя: <code>{esc(order.get('payout_wallet') or '—')}</code>",
            ]
        if order.get("deposit_address"):
            lines.append(f"Адрес приёма: <code>{esc(order['deposit_address'])}</code>")
        else:
            lines.append("⚠️ <b>Нужно назначить адрес для перевода криптовалюты.</b>")
    else:
        lines += [
            "",
            "💳 <b>Покупка криптовалюты:</b>",
            f"Кошелёк получателя: <code>{esc(order.get('payout_wallet') or '—')}</code>",
            f"Плательщик: {esc(order.get('payer_name') or '—')} ({esc(order.get('payer_bank') or '—')})",
            "⚠️ <b>Нужно выдать реквизиты для оплаты фиата.</b>"
            if order["status"] == "awaiting_requisites" else "Реквизиты для оплаты уже выданы.",
        ]
    lines += [
        "",
        f"Статус: <b>{esc(STATUSES.get(order['status'], {}).get('label', order['status']))}</b>",
        f"Создана: {esc(database.format_local(order['created_at']))} (МСК)",
    ]
    text = "\n".join(lines) + _admin_footer(order, base_url)
    return _truncate(text)


def admin_tx_submitted_text(order, base_url=""):
    text = (
        f"🔎 <b>Клиент отправил хэш транзакции · {esc(order['order_number'])}</b>\n"
        f"Пара: {esc(_pair_title(order))}\n"
        f"Клиент перевёл: <b>{esc(format_amount(order['amount_send'], order['asset']))}</b>\n"
        f"Ожидает получить: <b>{esc(format_amount(order['amount_receive'], order.get('receive_code') or order.get('fiat') or order.get('receive_asset')))}</b>\n"
        f"TxHash: <code>{esc(order['tx_hash'])}</code>\n"
        f"Клиент: {esc(order['customer_name'])}"
        + _admin_footer(order, base_url)
    )
    return _truncate(text)


def admin_proof_submitted_text(order, base_url=""):
    text = (
        f"🧾 <b>Клиент подтвердил оплату фиата · {esc(order['order_number'])}</b>\n"
        f"Пара: {esc(_pair_title(order))}\n"
        f"Оплачено: <b>{esc(format_amount(order['amount_send'], order['fiat']))}</b>\n"
        f"Клиент должен получить: <b>{esc(format_amount(order['amount_receive'], order['asset']))}</b>\n"
        f"Кошелёк: <code>{esc(order['payout_wallet'])}</code>\n"
        f"Плательщик: {esc(order.get('proof_payer_name') or order.get('payer_name') or '—')} "
        f"({esc(order.get('proof_payer_bank') or order.get('payer_bank') or '—')})\n"
        f"Референс платежа: <code>{esc(order.get('proof_reference') or '—')}</code>\n"
        f"Чек: {'прикреплён' if order.get('proof_file') else 'не прикреплён'}"
        + _admin_footer(order, base_url)
    )
    return _truncate(text)


def admin_cancelled_text(order, base_url=""):
    text = (
        f"✖️ <b>Клиент отменил заявку {esc(order['order_number'])}</b>\n"
        f"Пара: {esc(_pair_title(order))}\n"
        f"Клиент: {esc(order['customer_name'])}"
        + _admin_footer(order, base_url)
    )
    return _truncate(text)


# ---------------------------------------------------------------------------
# Тексты для клиента
# ---------------------------------------------------------------------------

USER_EVENT_TITLES = {
    "awaiting_tx": "📍 Адрес для перевода готов",
    "awaiting_fiat_payment": "💳 Реквизиты для оплаты готовы",
    "processing": "✅ Средства подтверждены",
    "completed": "🎉 Заявка завершена",
    "rejected": "❌ Заявка отклонена",
    "cancelled": "✖️ Заявка отменена",
}


def user_status_text(order, event, note="", base_url=""):
    d = order["direction"]
    if event == "awaiting_tx":
        head = "📍 <b>Адрес для перевода готов</b>"
        body = (
            f"Заявка <b>{esc(order['order_number'])}</b>\n"
            f"Переведите <b>{esc(format_amount(order['amount_send'], order['asset']))}</b> "
            f"в сети <b>{esc(NETWORKS.get(order['asset'] + ':' + order['network'], {}).get('short', order['network']))}</b> "
            f"по адресу:\n<code>{esc(order.get('deposit_address') or '')}</code>\n\n"
            "После перевода откройте заявку и отправьте хэш транзакции."
        )
    elif event == "awaiting_fiat_payment":
        head = "💳 <b>Реквизиты для оплаты готовы</b>"
        body = (
            f"Заявка <b>{esc(order['order_number'])}</b>\n"
            f"Оплатите <b>{esc(format_amount(order.get('payment_amount') or order['amount_send'], order['fiat']))}</b>\n"
            f"Банк: <b>{esc(order.get('payment_bank') or '')}</b>\n"
            f"Получатель: {esc(order.get('payment_recipient') or '')}\n"
            f"Реквизиты: <code>{esc(order.get('payment_details') or '')}</code>\n"
            + (f"Комментарий: {esc(order.get('payment_note'))}\n" if order.get("payment_note") else "")
            + "\nПосле оплаты откройте заявку, прикрепите чек и укажите номер операции."
        )
    elif event == "processing":
        head = "✅ <b>Средства подтверждены</b>"
        action = "Готовим выплату фиата на ваши реквизиты." if d == "sell" else "Отправляем криптовалюту на ваш кошелёк."
        body = f"Заявка <b>{esc(order['order_number'])}</b>\n{action}\nМы сообщим, когда выплата будет завершена."
    elif event == "completed":
        head = "🎉 <b>Заявка завершена</b>"
        if d == "sell":
            details = (
                f"Выплата <b>{esc(format_amount(order['amount_receive'], order['fiat']))}</b> выполнена на ваши реквизиты."
            )
            if order.get("payout_reference"):
                details += f"\nРеференс выплаты: <code>{esc(order['payout_reference'])}</code>"
        else:
            recv_asset = order.get("receive_asset") or order["asset"]
            recv_net = order.get("receive_network") or order["network"]
            details = (
                f"Криптовалюта <b>{esc(format_amount(order['amount_receive'], recv_asset))}</b> "
                f"отправлена в сети {esc(recv_net)}."
            )
            if order.get("payout_tx_hash"):
                details += f"\nХэш выплаты: <code>{esc(order['payout_tx_hash'])}</code>"
        body = f"Заявка <b>{esc(order['order_number'])}</b>\n{details}"
    elif event == "rejected":
        head = "❌ <b>Заявка отклонена</b>"
        body = f"Заявка <b>{esc(order['order_number'])}</b>\n"
        if order.get("reject_reason"):
            body += f"Причина: {esc(order['reject_reason'])}\n"
        body += "Если вы уже отправили средства, свяжитесь с поддержкой и укажите номер заявки."
    elif event == "cancelled":
        head = "✖️ <b>Заявка отменена</b>"
        body = f"Заявка <b>{esc(order['order_number'])}</b> отменена."
    else:
        head = "ℹ️ <b>Статус заявки обновлён</b>"
        body = f"Заявка <b>{esc(order['order_number'])}</b>: {esc(STATUSES.get(order['status'], {}).get('label', order['status']))}."

    if note:
        body += f"\n\n💬 {esc(note)}"
    text = f"{head}\n\n{body}"
    url = public_order_url(order, base_url)
    if url:
        text += f"\n\n🔗 <a href=\"{esc(url)}\">Открыть заявку</a>"
    return _truncate(f"{text}\n\n— {esc(config.APP_NAME)}")


def notify_admin_new_order(order, base_url=""):
    keyboard = admin_order_keyboard(order)
    # Сохраняем привычную подпись кнопки для ленты и старых проверок.
    keyboard["inline_keyboard"][0][0]["text"] = "⚙️ Открыть заявку в админке"
    return enqueue_admin(admin_new_order_text(order, base_url), keyboard, base_url)


def notify_admin_tx_submitted(order, base_url=""):
    keyboard = admin_order_keyboard(order)
    keyboard["inline_keyboard"][0][0]["text"] = "⚙️ Проверить транзакцию"
    return enqueue_admin(admin_tx_submitted_text(order, base_url), keyboard, base_url)


def notify_admin_proof_submitted(order, base_url=""):
    keyboard = admin_order_keyboard(order)
    keyboard["inline_keyboard"][0][0]["text"] = "⚙️ Проверить оплату"
    return enqueue_admin(admin_proof_submitted_text(order, base_url), keyboard, base_url)


def notify_admin_cancelled(order, base_url=""):
    keyboard = admin_order_keyboard(order)
    keyboard["inline_keyboard"][0][0]["text"] = "⚙️ Открыть заявку"
    return enqueue_admin(admin_cancelled_text(order, base_url), keyboard, base_url)


def notify_admin_support(thread, body, base_url=""):
    name = thread.get("customer_name") or "Клиент"
    tg = thread.get("telegram_id")
    who = f"{name}" + (f" · TG {tg}" if tg else "")
    url = ""
    base = _clean_base(base_url)
    if base:
        url = f"{base}/admin/support/{thread['id']}"
    text = (
        f"💬 <b>Новое сообщение в поддержку</b>\n"
        f"От: <b>{esc(who)}</b>\n\n"
        f"{esc(body)}"
    )
    if url:
        text += f"\n\n🔗 <a href=\"{esc(url)}\">Открыть диалог</a>"
    keyboard = {"inline_keyboard": [[{"text": "💬 Открыть поддержку", "callback_data": f"sp:{thread['id']}"}]]}
    return enqueue_admin(_truncate(text), keyboard, base_url)


def notify_user_status(order, event, note="", base_url=""):
    chat_id = order.get("telegram_id")
    if not chat_id:
        return None
    url = public_order_url(order, base_url)
    return enqueue(chat_id, user_status_text(order, event, note=note, base_url=base_url),
                   user_button("Открыть заявку", url))


# ---------------------------------------------------------------------------
# Отправка очереди (вызывается из bot.py и тестов)
# ---------------------------------------------------------------------------

PERMANENT_ERRORS = ("chat not found", "bot was blocked", "user is deactivated", "forbidden", "bot can't initiate")


def process_pending_notifications(send_func, limit=20, logger=None):
    """Отправляет до `limit`pending-уведомлений. Возвращает (sent, failed_or_retry)."""
    logger = logger or log
    now_ts = time.time()
    with database.db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM notifications WHERE status = 'pending' AND next_attempt_ts <= ? "
            "ORDER BY id LIMIT ?",
            (now_ts, int(limit)),
        ).fetchall()
    sent = 0
    failed = 0
    for row in rows:
        try:
            markup = json.loads(row["reply_markup"]) if row["reply_markup"] else None
            result = send_func(str(row["chat_id"]), row["text"], markup)
            if isinstance(result, dict) and result.get("ok") is False:
                raise RuntimeError(result.get("description") or "Telegram API: send failed")
            message_id = result.get("message_id") if isinstance(result, dict) else None
            with database.db_session() as conn:
                conn.execute(
                    "UPDATE notifications SET status = 'sent', sent_at = ?, error = '', "
                    "telegram_message_id = ? WHERE id = ?",
                    (database.iso(), message_id, row["id"]),
                )
            sent += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            error_text = str(exc)[:500]
            attempts = int(row["attempts"] or 0) + 1
            permanent = any(part in error_text.lower() for part in PERMANENT_ERRORS)
            status = "failed" if permanent or attempts >= 5 else "pending"
            next_attempt = now_ts + min(300, 15 * (2 ** min(attempts - 1, 4)))
            with database.db_session() as conn:
                conn.execute(
                    "UPDATE notifications SET attempts = ?, status = ?, error = ?, next_attempt_ts = ? WHERE id = ?",
                    (attempts, status, error_text, next_attempt, row["id"]),
                )
            logger.warning("Уведомление #%s не отправлено (попытка %s): %s", row["id"], attempts, error_text)
    return sent, failed
