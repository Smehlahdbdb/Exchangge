# -*- coding: utf-8 -*-
"""Админ-панель ShadowEchange внутри Telegram-бота.

Администратор получает новые сделки в чат, видит логи и управляет заявками
кнопками: адрес, реквизиты, подтверждение, выплата, отклонение, заметки.
"""

import html

import config
import database
import notifications
import orders
import pricing
import rates
import runtime_settings
import support
from constants import NETWORKS, PRE_SUBMIT_STATUSES, STATUSES, STATUS_GROUPS

PAGE_SIZE = 6


def esc(value):
    return html.escape(str(value if value is not None else ""), quote=False)


def is_admin(telegram_id, chat_id=None):
    return database.is_admin_actor(telegram_id, chat_id)


def _reply(send_func, chat_id, text, reply_markup=None):
    return send_func(str(chat_id), text, reply_markup)


def _base_url():
    return notifications.get_base_url("")


def home_text():
    stats = orders.admin_stats()
    missing = orders.missing_wallet_settings()
    pending = failed = 0
    with database.db_session() as conn:
        pending = conn.execute("SELECT COUNT(*) AS c FROM notifications WHERE status = 'pending'").fetchone()["c"]
        failed = conn.execute("SELECT COUNT(*) AS c FROM notifications WHERE status = 'failed'").fetchone()["c"]
    lines = [
        f"⚙️ <b>Админка {esc(config.APP_NAME)}</b>",
        "",
        f"Всего сделок: <b>{stats['total']}</b>",
        f"Сегодня создано: <b>{stats['created_today']}</b> · завершено: <b>{stats['completed_today']}</b>",
        f"Требуют внимания: <b>{stats['attention']}</b>",
        f"Ждут клиента: <b>{stats['waiting']}</b>",
        f"В работе: <b>{stats['processing']}</b>",
        f"Завершено: <b>{stats['completed']}</b> · закрыто: <b>{stats['closed']}</b>",
        f"Оборот завершённых: <b>${esc(pricing.format_plain(stats['completed_usd'], 2))}</b>",
        "",
        f"Очередь уведомлений: {pending} ожидают, {failed} с ошибкой",
    ]
    if missing:
        labels = ", ".join(item["label"] for item in missing[:6])
        extra = f" и ещё {len(missing) - 6}" if len(missing) > 6 else ""
        lines += ["", f"⚠️ Не заданы адреса кошельков: {esc(labels)}{extra}"]
    lines += ["", "Новые сделки приходят в этот чат. Управляйте ими кнопками ниже."]
    return "\n".join(lines)


def show_home(send_func, chat_id, telegram_id=None):
    database.clear_bot_session(telegram_id or chat_id)
    return _reply(send_func, chat_id, home_text(), notifications.admin_home_keyboard())


def _order_or_none(order_id):
    try:
        raw = orders.get_order(int(order_id))
    except (TypeError, ValueError):
        return None
    return orders.decorate_order(raw, with_events=True) if raw else None


def order_card_text(order):
    d = orders.decorate_order(order, with_events=False) if "status_label" not in order else order
    send_code, receive_code = d["send_code"], d["receive_code"]
    lines = [
        f"📋 <b>Сделка {esc(d['order_number'])}</b>",
        f"Статус: <b>{esc(d['status_label'])}</b>",
        f"Направление: {esc(d['direction_info'].get('label', d['direction']))}",
        f"Пара: {esc(d.get('pair_label') or (d['asset'] + ' / ' + (d['fiat'] or d.get('receive_asset') or '')))}",
        "",
        f"Клиент отправляет: <b>{esc(pricing.format_amount(d['amount_send'], send_code))}</b>",
        f"Клиент получает: <b>{esc(pricing.format_amount(d['amount_receive'], receive_code))}</b>",
        f"Курс: {esc(pricing.format_rate(d['customer_rate'], d['asset'], d['fiat'] or d.get('receive_asset') or '', 6))}",
        f"Объём: ≈ ${esc(pricing.format_plain(d.get('usd_volume') or 0, 2))}",
        f"Курс до: {esc(database.format_local(d['quote_expires_at']))} (МСК)",
        "",
        f"👤 {esc(d['customer_name'])}",
    ]
    contacts = []
    if d.get("contact_telegram"):
        contacts.append("@" + str(d["contact_telegram"]).lstrip("@"))
    if d.get("contact_email"):
        contacts.append(d["contact_email"])
    if d.get("telegram_id"):
        contacts.append(f"TG ID {d['telegram_id']}")
    lines.append("Контакты: " + esc(" · ".join(contacts) if contacts else "не указаны"))
    if d["direction"] in ("sell", "swap"):
        lines += [
            "",
            f"Адрес приёма: <code>{esc(d.get('deposit_address') or 'ещё не назначен')}</code>",
        ]
        if d["direction"] == "sell":
            lines += [
                f"Банк выплаты: {esc(d.get('bank_name') or '—')}",
                f"Получатель: {esc(d.get('payout_recipient') or '—')}",
                f"Реквизиты: <code>{esc(d.get('payout_details') or '—')}</code>",
            ]
        else:
            lines.append(f"Кошелёк клиента: <code>{esc(d.get('payout_wallet') or '—')}</code>")
        if d.get("tx_hash"):
            lines.append(f"TxHash клиента: <code>{esc(d['tx_hash'])}</code>")
        if d.get("payout_reference"):
            lines.append(f"Референс выплаты: <code>{esc(d['payout_reference'])}</code>")
        if d.get("payout_tx_hash"):
            lines.append(f"Хэш выплаты: <code>{esc(d['payout_tx_hash'])}</code>")
    else:
        lines += [
            "",
            f"Кошелёк клиента: <code>{esc(d.get('payout_wallet') or '—')}</code>",
            f"Плательщик: {esc(d.get('payer_name') or '—')} ({esc(d.get('payer_bank') or '—')})",
        ]
        if d.get("payment_details"):
            lines += [
                f"Банк оплаты: {esc(d.get('payment_bank') or '—')}",
                f"Получатель оплаты: {esc(d.get('payment_recipient') or '—')}",
                f"Реквизиты оплаты: <code>{esc(d.get('payment_details'))}</code>",
            ]
        if d.get("proof_reference"):
            lines += [
                f"Плательщик по чеку: {esc(d.get('proof_payer_name') or '—')} ({esc(d.get('proof_payer_bank') or '—')})",
                f"Референс платежа: <code>{esc(d.get('proof_reference'))}</code>",
                f"Чек: {'прикреплён' if d.get('proof_file') else 'нет'}",
            ]
        if d.get("payout_tx_hash"):
            lines.append(f"Хэш выплаты: <code>{esc(d['payout_tx_hash'])}</code>")
    if d.get("client_note"):
        lines += ["", f"💬 Клиенту: {esc(d['client_note'])}"]
    if d.get("admin_comment"):
        lines += ["", f"📝 Заметка: {esc(d['admin_comment'])}"]
    if d.get("reject_reason"):
        lines += ["", f"❌ Причина отклонения: {esc(d['reject_reason'])}"]
    if d.get("is_expired"):
        lines += ["", "⚠️ Срок фиксации курса истёк."]
    lines += ["", f"Создана: {esc(database.format_local(d['created_at']))} (МСК)"]
    return "\n".join(lines)


def show_order(send_func, chat_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.", notifications.admin_home_keyboard())
    extra = [[{"text": "⬅️ В админку", "callback_data": "a"}]]
    return _reply(send_func, chat_id, order_card_text(order), notifications.admin_order_keyboard(order, extra))


def show_order_log(send_func, chat_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.", notifications.admin_home_keyboard())
    events = order.get("events") or orders.get_events(order["id"])
    lines = [f"📜 <b>Лог сделки {esc(order['order_number'])}</b>", ""]
    if not events:
        lines.append("Событий пока нет.")
    for event in events[-20:]:
        actor = {"client": "клиент", "admin": "админ", "system": "система"}.get(event.get("actor"), event.get("actor"))
        status = STATUSES.get(event.get("status"), {}).get("short", event.get("status"))
        lines.append(
            f"• {esc(database.format_local(event.get('created_at')))} · {esc(actor)} · {esc(status)}\n"
            f"  {esc(event.get('message') or '')}"
        )
    kb = {"inline_keyboard": [
        [{"text": "📋 Карточка", "callback_data": f"ao:{order['id']}"}],
        [{"text": "⬅️ В админку", "callback_data": "a"}],
    ]}
    return _reply(send_func, chat_id, "\n".join(lines), kb)


def show_list(send_func, chat_id, group, page):
    try:
        page = max(0, int(page))
    except (TypeError, ValueError):
        page = 0
    query_group = "" if group in ("", "all") else group
    items, total = orders.query_admin_orders(group=query_group, limit=PAGE_SIZE, offset=page * PAGE_SIZE)
    title = "Все сделки" if group in ("", "all") else STATUS_GROUPS.get(group, {}).get("label", group)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    lines = [f"📦 <b>{esc(title)}</b>", f"Найдено: {total} · стр. {page + 1}/{pages}", ""]
    keyboard = []
    if not items:
        lines.append("В этой группе пока пусто.")
    for item in items:
        d = orders.decorate_order(item)
        send_code, receive_code = d["send_code"], d["receive_code"]
        lines.append(
            f"<b>{esc(d['order_number'])}</b> · {esc(d['status_short'])}\n"
            f"  {esc(pricing.format_amount(d['amount_send'], send_code))} → "
            f"{esc(pricing.format_amount(d['amount_receive'], receive_code))}\n"
            f"  {esc(d['customer_name'])} · {esc(database.format_local(d['created_at']))}"
        )
        keyboard.append([{"text": f"{d['order_number']} · {d['status_short']}", "callback_data": f"ao:{d['id']}"}])
    nav = []
    if page > 0:
        nav.append({"text": "← Назад", "callback_data": f"al:{group}:{page - 1}"})
    if (page + 1) * PAGE_SIZE < total:
        nav.append({"text": "Вперёд →", "callback_data": f"al:{group}:{page + 1}"})
    if nav:
        keyboard.append(nav)
    keyboard.append([{"text": "⬅️ В админку", "callback_data": "a"}])
    return _reply(send_func, chat_id, "\n".join(lines), {"inline_keyboard": keyboard})


def show_logs(send_func, chat_id):
    events = orders.recent_events(12)
    notes = orders.recent_notifications(8)
    lines = ["📜 <b>Логи системы</b>", "", "<b>Последние события сделок</b>"]
    if not events:
        lines.append("Событий пока нет.")
    for event in events:
        actor = {"client": "клиент", "admin": "админ", "system": "система"}.get(event.get("actor"), event.get("actor"))
        lines.append(
            f"• {esc(database.format_local(event.get('created_at')))} · "
            f"<b>{esc(event.get('order_number'))}</b> · {esc(actor)}\n"
            f"  {esc(event.get('message') or '')}"
        )
    lines += ["", "<b>Очередь уведомлений</b>"]
    if not notes:
        lines.append("Очередь пуста.")
    for note in notes:
        preview = (note.get("text") or "").replace("\n", " ")
        if len(preview) > 80:
            preview = preview[:79] + "…"
        err = f" · {note['error']}" if note.get("error") else ""
        lines.append(
            f"• #{note['id']} · {esc(note.get('status'))} · чат {esc(note.get('chat_id'))}{esc(err)}\n"
            f"  {esc(preview)}"
        )
    kb = {"inline_keyboard": [
        [{"text": "🔄 Обновить логи", "callback_data": "lg"}],
        [{"text": "⬅️ В админку", "callback_data": "a"}],
    ]}
    return _reply(send_func, chat_id, "\n".join(lines), kb)


def show_settings(send_func, chat_id):
    missing = orders.missing_wallet_settings()
    admin_chat = database.get_admin_chat_id() or "не задан"
    lines = [
        "⚙️ <b>Настройки</b>",
        "",
        f"Чат администратора: <code>{esc(admin_chat)}</code>",
        f"Комиссия: {esc(pricing.format_fee_percent(runtime_settings.get_fee_percent()))}%",
        f"Лимиты: ${esc(pricing._plain(runtime_settings.get_min_order_usd()))} – ${esc(pricing._plain(runtime_settings.get_max_order_usd()))}",
        f"Фиксация курса: {esc(config.QUOTE_TTL_MINUTES)} мин",
        "",
        "<b>Адреса приёма криптовалюты</b>",
    ]
    keyboard = []
    for key, info in NETWORKS.items():
        wallet = orders.get_default_wallet(info["asset"], info["network"])
        mark = "✅" if wallet else "⚠️"
        shown = wallet if wallet else "не задан"
        lines.append(f"{mark} {esc(info['label'])}: <code>{esc(shown)}</code>")
        keyboard.append([{"text": f"{'Изменить' if wallet else 'Задать'} {info['short']}", "callback_data": f"sw:{key}"}])
    if missing:
        lines += ["", f"Не заполнено адресов: {len(missing)}"]
    keyboard.append([{"text": "📈 Обновить курсы", "callback_data": "rt"}])
    keyboard.append([{"text": "⬅️ В админку", "callback_data": "a"}])
    return _reply(send_func, chat_id, "\n".join(lines), {"inline_keyboard": keyboard})


def show_rates(send_func, chat_id, service=None):
    service = service or rates.RateService()
    try:
        service.refresh_async(force=True)
    except Exception:
        pass
    snap = service.get_snapshot()
    payload = pricing.build_rates_payload(snap, runtime_settings.get_fee_percent())
    source = payload.get("source", {})
    lines = [
        "📈 <b>Курсы и диагностика</b>",
        f"Источник: {esc(source.get('label', '—'))}",
        f"Обновлено: {esc(database.format_local(snap.get('updated_at')))} (МСК)",
        f"Google: {esc(source.get('google_count', '—'))}/{esc(source.get('total_count', '—'))}",
        "",
        "Обновление запущено в фоне. Через несколько секунд откройте раздел ещё раз.",
    ]
    kb = {"inline_keyboard": [
        [{"text": "🔄 Обновить", "callback_data": "rt"}],
        [{"text": "⬅️ В админку", "callback_data": "a"}],
    ]}
    return _reply(send_func, chat_id, "\n".join(lines), kb)


def _ask(send_func, chat_id, telegram_id, state, payload, text):
    database.set_bot_session(telegram_id, state, payload)
    kb = {"inline_keyboard": [[{"text": "Отмена ввода", "callback_data": "a"}]]}
    return _reply(send_func, chat_id, text, kb)


def start_set_address(send_func, chat_id, telegram_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.")
    default = orders.get_default_wallet(order["asset"], order["network"])
    text = (
        f"📍 Пришлите адрес для сделки <b>{esc(order['order_number'])}</b>\n"
        f"Сеть: <b>{esc(order['network_label'] or order['network'])}</b>"
    )
    kb_rows = []
    if default:
        text += f"\n\nАдрес по умолчанию:\n<code>{esc(default)}</code>"
        kb_rows.append([{"text": "Использовать адрес по умолчанию", "callback_data": f"ad:{order['id']}"}])
    kb_rows.append([{"text": "Отмена ввода", "callback_data": f"ao:{order['id']}"}])
    database.set_bot_session(telegram_id, f"address:{order['id']}", {"order_id": order["id"]})
    return _reply(send_func, chat_id, text, {"inline_keyboard": kb_rows})


def apply_default_address(send_func, chat_id, telegram_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.")
    default = orders.get_default_wallet(order["asset"], order["network"])
    if not default:
        return start_set_address(send_func, chat_id, telegram_id, order_id)
    try:
        orders.admin_set_address(order["id"], default, save_default=True, base_url=_base_url())
    except orders.OrderError as exc:
        return _reply(send_func, chat_id, f"⚠️ {esc(exc.message)}")
    database.clear_bot_session(telegram_id)
    _reply(send_func, chat_id, f"✅ Адрес для {esc(order['order_number'])} назначен.")
    return show_order(send_func, chat_id, order["id"])


def start_requisites(send_func, chat_id, telegram_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.")
    return _ask(
        send_func, chat_id, telegram_id, f"req_bank:{order['id']}",
        {"order_id": order["id"]},
        f"💳 Реквизиты для <b>{esc(order['order_number'])}</b>\n\nПришлите банк получателя платежа.",
    )


def start_complete(send_func, chat_id, telegram_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.")
    if order["status"] != "processing":
        return _reply(send_func, chat_id, "⚠️ Завершить можно только сделку в работе.",
                      notifications.admin_order_keyboard(order))
    if order["direction"] == "sell":
        return _ask(
            send_func, chat_id, telegram_id, f"complete_ref:{order['id']}",
            {"order_id": order["id"]},
            f"🏁 Завершение {esc(order['order_number'])}\n\nПришлите референс или номер выплаты фиата.",
        )
    return _ask(
        send_func, chat_id, telegram_id, f"complete_hash:{order['id']}",
        {"order_id": order["id"]},
        f"🏁 Завершение {esc(order['order_number'])}\n\nПришлите хэш транзакции выплаты криптовалюты.",
    )


def start_reject(send_func, chat_id, telegram_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.")
    return _ask(
        send_func, chat_id, telegram_id, f"reject:{order['id']}",
        {"order_id": order["id"]},
        f"❌ Отклонение {esc(order['order_number'])}\n\nПришлите причину отклонения. Её увидит клиент.",
    )


def start_cancel(send_func, chat_id, telegram_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.")
    if order["status"] not in PRE_SUBMIT_STATUSES:
        return _reply(send_func, chat_id, "⚠️ Отменить можно только сделку до отправки средств. Используйте отклонение.")
    return _ask(
        send_func, chat_id, telegram_id, f"cancel:{order['id']}",
        {"order_id": order["id"]},
        f"✖️ Отмена {esc(order['order_number'])}\n\nПришлите комментарий или /skip.",
    )


def start_note(send_func, chat_id, telegram_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.")
    current = order.get("admin_comment") or "пусто"
    return _ask(
        send_func, chat_id, telegram_id, f"note:{order['id']}",
        {"order_id": order["id"]},
        f"📝 Внутренняя заметка {esc(order['order_number'])}\nСейчас: {esc(current)}\n\nПришлите новый текст заметки.",
    )


def start_search(send_func, chat_id, telegram_id):
    return _ask(
        send_func, chat_id, telegram_id, "search", {},
        "🔎 Пришлите номер сделки, имя, Telegram, банк или хэш.",
    )


def start_wallet(send_func, chat_id, telegram_id, key):
    info = NETWORKS.get(key)
    if not info:
        return _reply(send_func, chat_id, "⚠️ Неизвестная сеть.")
    current = orders.get_default_wallet(info["asset"], info["network"]) or "не задан"
    return _ask(
        send_func, chat_id, telegram_id, f"wallet:{key}",
        {"key": key},
        f"Пришлите адрес для <b>{esc(info['label'])}</b>.\nСейчас: <code>{esc(current)}</code>\n"
        "Чтобы очистить адрес, отправьте «-».",
    )


def send_receipt(send_func, send_file, chat_id, order_id):
    order = _order_or_none(order_id)
    if not order:
        return _reply(send_func, chat_id, "⚠️ Сделка не найдена.")
    path = orders.receipt_abs_path(order)
    if not path or not path.exists():
        return _reply(send_func, chat_id, "⚠️ Чек по этой сделке не найден.")
    caption = f"Чек по сделке {order['order_number']}"
    if send_file:
        try:
            send_file(str(chat_id), str(path), caption)
            return True
        except Exception as exc:  # noqa: BLE001
            return _reply(send_func, chat_id, f"⚠️ Не удалось отправить чек: {esc(exc)}")
    return _reply(send_func, chat_id, f"Чек сохранён на сервере: <code>{esc(path.name)}</code>")


def confirm_receipt(send_func, chat_id, order_id):
    try:
        order = orders.admin_transition(int(order_id), "confirm_receipt", base_url=_base_url())
    except orders.OrderError as exc:
        return _reply(send_func, chat_id, f"⚠️ {esc(exc.message)}")
    _reply(send_func, chat_id, f"✅ Средства по {esc(order['order_number'])} подтверждены. Сделка в работе.")
    return show_order(send_func, chat_id, order["id"])


def show_support(send_func, chat_id):
    threads = support.list_threads(12)
    unread = support.unread_admin_count()
    lines = [
        "💬 <b>Поддержка Mini App</b>",
        "",
        f"Непрочитанных сообщений: <b>{unread}</b>",
        "Ответы видит пользователь только внутри Mini App.",
    ]
    keyboard = []
    if not threads:
        lines += ["", "Пока нет обращений."]
    for thread in threads:
        name = thread.get("customer_name") or "Клиент"
        preview = (thread.get("last_body") or "без сообщений")[:40]
        mark = "● " if thread.get("unread_admin") else ""
        keyboard.append([{
            "text": f"{mark}{name}: {preview}",
            "callback_data": f"sp:{thread['id']}",
        }])
    keyboard.append([{"text": "⬅️ В админку", "callback_data": "a"}])
    return _reply(send_func, chat_id, "\n".join(lines), {"inline_keyboard": keyboard})


def show_support_thread(send_func, chat_id, telegram_id, thread_id):
    try:
        thread_id = int(thread_id)
    except (TypeError, ValueError):
        return _reply(send_func, chat_id, "⚠️ Диалог не найден.")
    thread = support.get_thread(thread_id)
    if not thread:
        return _reply(send_func, chat_id, "⚠️ Диалог не найден.")
    support.mark_admin_read(thread_id)
    messages = support.list_messages(thread_id)[-12:]
    name = thread.get("customer_name") or "Клиент"
    lines = [f"💬 <b>Диалог · {esc(name)}</b>", ""]
    if thread.get("telegram_id"):
        lines.append(f"Telegram ID: <code>{esc(thread['telegram_id'])}</code>")
    for msg in messages:
        who = "Оператор" if msg["sender"] == "admin" else "Клиент"
        lines.append(f"<b>{who}:</b> {esc(msg['body'])}")
    if not messages:
        lines.append("Сообщений пока нет.")
    database.set_bot_session(telegram_id, f"support_reply:{thread_id}", {"thread_id": thread_id})
    lines += ["", "Пришлите текст ответа. Он появится у клиента в Mini App."]
    kb = {"inline_keyboard": [
        [{"text": "⬅️ К диалогам", "callback_data": "sp"}],
        [{"text": "⬅️ В админку", "callback_data": "a"}],
    ]}
    return _reply(send_func, chat_id, "\n".join(lines), kb)


def handle_callback(data, send_func, chat_id, telegram_id, service=None, send_file=None):
    data = data or ""
    if data in ("a", "admin"):
        return show_home(send_func, chat_id, telegram_id)
    if data == "lg":
        return show_logs(send_func, chat_id)
    if data == "st":
        return show_settings(send_func, chat_id)
    if data == "rt":
        return show_rates(send_func, chat_id, service=service)
    if data == "as":
        return start_search(send_func, chat_id, telegram_id)
    if data.startswith("al:"):
        parts = data.split(":")
        group = parts[1] if len(parts) > 1 else "all"
        page = parts[2] if len(parts) > 2 else "0"
        return show_list(send_func, chat_id, group, page)
    if data.startswith("sw:"):
        return start_wallet(send_func, chat_id, telegram_id, data[3:])
    if data == "sp":
        return show_support(send_func, chat_id)
    if data.startswith("sp:"):
        return show_support_thread(send_func, chat_id, telegram_id, data[3:])
    action, _, rest = data.partition(":")
    if not rest:
        return show_home(send_func, chat_id)
    try:
        order_id = int(rest)
    except ValueError:
        return _reply(send_func, chat_id, "⚠️ Кнопка устарела. Откройте /admin.")
    mapping = {
        "ao": lambda: show_order(send_func, chat_id, order_id),
        "ae": lambda: show_order_log(send_func, chat_id, order_id),
        "aa": lambda: start_set_address(send_func, chat_id, telegram_id, order_id),
        "ad": lambda: apply_default_address(send_func, chat_id, telegram_id, order_id),
        "ar": lambda: start_requisites(send_func, chat_id, telegram_id, order_id),
        "ac": lambda: confirm_receipt(send_func, chat_id, order_id),
        "af": lambda: start_complete(send_func, chat_id, telegram_id, order_id),
        "aj": lambda: start_reject(send_func, chat_id, telegram_id, order_id),
        "ax": lambda: start_cancel(send_func, chat_id, telegram_id, order_id),
        "an": lambda: start_note(send_func, chat_id, telegram_id, order_id),
        "ap": lambda: send_receipt(send_func, send_file, chat_id, order_id),
    }
    handler = mapping.get(action)
    if not handler:
        return _reply(send_func, chat_id, "⚠️ Кнопка устарела. Откройте /admin.")
    return handler()


def _finish_ok(send_func, chat_id, telegram_id, message, order_id):
    database.clear_bot_session(telegram_id)
    _reply(send_func, chat_id, message)
    return show_order(send_func, chat_id, order_id)


def handle_text(text, send_func, chat_id, telegram_id):
    """Обрабатывает ввод администратора в активной сессии. True, если сообщение съедено."""
    state, payload = database.get_bot_session(telegram_id)
    raw = (text or "").strip()
    if raw in ("/cancel", "/admin"):
        if state:
            database.clear_bot_session(telegram_id)
        if raw == "/admin" or state:
            show_home(send_func, chat_id)
            return True
        return False
    if not state:
        number = raw.upper()
        if number.startswith(config.order_prefix() + "-") or number.startswith("SE-"):
            found = orders.get_order_by_number(number)
            if found:
                show_order(send_func, chat_id, found["id"])
                return True
        return False

    if state == "search":
        items, total = orders.query_admin_orders(q=raw, limit=PAGE_SIZE, offset=0)
        database.clear_bot_session(telegram_id)
        if not items:
            _reply(send_func, chat_id, "Ничего не найдено.", notifications.admin_home_keyboard())
            return True
        lines = [f"🔎 Найдено: {total}", ""]
        keyboard = []
        for item in items:
            d = orders.decorate_order(item)
            lines.append(f"<b>{esc(d['order_number'])}</b> · {esc(d['status_short'])} · {esc(d['customer_name'])}")
            keyboard.append([{"text": d["order_number"], "callback_data": f"ao:{d['id']}"}])
        keyboard.append([{"text": "⬅️ В админку", "callback_data": "a"}])
        _reply(send_func, chat_id, "\n".join(lines), {"inline_keyboard": keyboard})
        return True

    order_id = payload.get("order_id")
    try:
        if state.startswith("address:"):
            orders.admin_set_address(order_id, raw, save_default=True, base_url=_base_url())
            return _finish_ok(send_func, chat_id, telegram_id, "✅ Адрес назначен и отправлен клиенту.", order_id)
        if state.startswith("req_bank:"):
            payload["payment_bank"] = raw
            return _ask(send_func, chat_id, telegram_id, f"req_recipient:{order_id}", payload,
                        "Пришлите ФИО или название получателя платежа.")
        if state.startswith("req_recipient:"):
            payload["payment_recipient"] = raw
            return _ask(send_func, chat_id, telegram_id, f"req_details:{order_id}", payload,
                        "Пришлите реквизиты: карту, счёт, телефон или ссылку.")
        if state.startswith("req_details:"):
            payload["payment_details"] = raw
            return _ask(send_func, chat_id, telegram_id, f"req_note:{order_id}", payload,
                        "Пришлите комментарий к оплате или /skip.")
        if state.startswith("req_note:"):
            payload["payment_note"] = "" if raw == "/skip" else raw
            orders.admin_set_requisites(order_id, payload, base_url=_base_url())
            return _finish_ok(send_func, chat_id, telegram_id, "✅ Реквизиты выданы и отправлены клиенту.", order_id)
        if state.startswith("complete_ref:"):
            orders.admin_transition(order_id, "complete", payout_reference=raw, base_url=_base_url())
            return _finish_ok(send_func, chat_id, telegram_id, "✅ Сделка завершена.", order_id)
        if state.startswith("complete_hash:"):
            orders.admin_transition(order_id, "complete", payout_tx_hash=raw, base_url=_base_url())
            return _finish_ok(send_func, chat_id, telegram_id, "✅ Сделка завершена.", order_id)
        if state.startswith("reject:"):
            orders.admin_transition(order_id, "reject", note=raw, base_url=_base_url())
            return _finish_ok(send_func, chat_id, telegram_id, "❌ Сделка отклонена.", order_id)
        if state.startswith("cancel:"):
            note = "" if raw == "/skip" else raw
            orders.admin_transition(order_id, "cancel", note=note, base_url=_base_url())
            return _finish_ok(send_func, chat_id, telegram_id, "✖️ Сделка отменена.", order_id)
        if state.startswith("support_reply:"):
            thread_id = payload.get("thread_id")
            try:
                support.admin_reply(thread_id, raw, base_url=_base_url())
            except orders.OrderError as exc:
                return _reply(send_func, chat_id, f"⚠️ {esc(exc.message)}")
            database.clear_bot_session(telegram_id)
            _reply(send_func, chat_id, "✅ Ответ отправлен в Mini App.")
            return show_support_thread(send_func, chat_id, telegram_id, thread_id)
        if state.startswith("note:"):
            orders.admin_update_internal_note(order_id, raw)
            return _finish_ok(send_func, chat_id, telegram_id, "📝 Заметка сохранена.", order_id)
        if state.startswith("wallet:"):
            key = payload.get("key") or state.split(":", 1)[-1]
            info = NETWORKS.get(key)
            if not info:
                database.clear_bot_session(telegram_id)
                return _reply(send_func, chat_id, "⚠️ Неизвестная сеть.")
            value = "" if raw == "-" else raw
            if value and not orders.validate_wallet(info["network"], value):
                return _reply(send_func, chat_id, f"⚠️ Некорректный адрес для сети {esc(info['network'])}. Пришлите адрес ещё раз.")
            orders.set_default_wallet(info["asset"], info["network"], value)
            database.clear_bot_session(telegram_id)
            _reply(send_func, chat_id, f"✅ Адрес для {esc(info['label'])} сохранён.")
            return show_settings(send_func, chat_id)
    except orders.OrderError as exc:
        return _reply(send_func, chat_id, f"⚠️ {esc(exc.message)}\nПришлите значение ещё раз или /cancel.")
    except (TypeError, ValueError):
        database.clear_bot_session(telegram_id)
        return _reply(send_func, chat_id, "⚠️ Сессия сброшена. Откройте /admin.")

    database.clear_bot_session(telegram_id)
    return _reply(send_func, chat_id, "⚠️ Неизвестное состояние. Откройте /admin.")


def is_admin_callback(data):
    data = data or ""
    if data in ("a", "admin", "lg", "st", "rt", "as", "sp"):
        return True
    prefixes = ("al:", "ao:", "ae:", "aa:", "ad:", "ar:", "ac:", "af:", "aj:", "ax:", "an:", "ap:", "sw:", "sp:")
    return data.startswith(prefixes)
