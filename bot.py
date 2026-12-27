# -*- coding: utf-8 -*-
"""Telegram-бот ShadowEchange: меню, курсы, заявки, привязка админа и уведомления.

Запуск:  python bot.py
Проверка токена:  python bot.py --check
Бот работает через long polling и использует ту же SQLite-базу, что сайт и Mini App.
"""

import argparse
import hmac
import html
import json
import logging
import sys
import threading
import time
from pathlib import Path

import requests

import bot_admin
import config
import database
import notifications
import orders
import pricing
import rates
import runtime_settings
from constants import POPULAR_PAIRS, STATUSES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("shadowechange.bot")

API_ROOT = "https://api.telegram.org/bot{token}/{method}"
BOT_BANNER_PATH = Path(__file__).resolve().parent / "static" / "img" / "bot-banner.png"
_rates_service = None


class TelegramApiError(RuntimeError):
    pass


def esc(value):
    return html.escape(str(value if value is not None else ""), quote=False)


def api_call(method, params=None, token=None, timeout=35):
    token = token or config.BOT_TOKEN
    if not token:
        raise TelegramApiError("BOT_TOKEN не задан")
    url = API_ROOT.format(token=token, method=method)
    try:
        resp = requests.post(url, json=params or {}, timeout=timeout)
    except requests.RequestException as exc:
        raise TelegramApiError(f"Сеть Telegram недоступна: {exc.__class__.__name__}") from exc
    try:
        data = resp.json()
    except ValueError as exc:
        raise TelegramApiError(f"Telegram API вернул не JSON (HTTP {resp.status_code})") from exc
    if not data.get("ok"):
        raise TelegramApiError(str(data.get("description") or f"HTTP {resp.status_code}"))
    return data.get("result")


def send_message(chat_id, text, reply_markup=None, token=None):
    params = {
        "chat_id": str(chat_id),
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        params["reply_markup"] = reply_markup
    result = api_call("sendMessage", params, token=token)
    return result if isinstance(result, dict) else {"ok": True}


def send_photo(chat_id, path, caption="", reply_markup=None, token=None):
    token = token or config.BOT_TOKEN
    if not token:
        raise TelegramApiError("BOT_TOKEN не задан")
    url = API_ROOT.format(token=token, method="sendPhoto")
    data = {"chat_id": str(chat_id), "caption": caption or "", "parse_mode": "HTML"}
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    try:
        with open(path, "rb") as fh:
            resp = requests.post(url, data=data, files={"photo": fh}, timeout=60)
    except OSError as exc:
        raise TelegramApiError(f"Не удалось прочитать файл: {exc}") from exc
    except requests.RequestException as exc:
        raise TelegramApiError(f"Сеть Telegram недоступна: {exc.__class__.__name__}") from exc
    try:
        payload = resp.json()
    except ValueError as exc:
        raise TelegramApiError(f"Telegram API вернул не JSON (HTTP {resp.status_code})") from exc
    if not payload.get("ok"):
        raise TelegramApiError(str(payload.get("description") or f"HTTP {resp.status_code}"))
    return payload.get("result")


def answer_callback(callback_id, text=""):
    try:
        api_call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:180]}, timeout=10)
    except TelegramApiError as exc:
        log.debug("answerCallbackQuery: %s", exc)


def send_document(chat_id, path, caption="", token=None):
    token = token or config.BOT_TOKEN
    if not token:
        raise TelegramApiError("BOT_TOKEN не задан")
    url = API_ROOT.format(token=token, method="sendDocument")
    try:
        with open(path, "rb") as fh:
            resp = requests.post(
                url,
                data={"chat_id": str(chat_id), "caption": caption or "", "parse_mode": "HTML"},
                files={"document": fh},
                timeout=60,
            )
    except OSError as exc:
        raise TelegramApiError(f"Не удалось прочитать файл: {exc}") from exc
    except requests.RequestException as exc:
        raise TelegramApiError(f"Сеть Telegram недоступна: {exc.__class__.__name__}") from exc
    try:
        data = resp.json()
    except ValueError as exc:
        raise TelegramApiError(f"Telegram API вернул не JSON (HTTP {resp.status_code})") from exc
    if not data.get("ok"):
        raise TelegramApiError(str(data.get("description") or f"HTTP {resp.status_code}"))
    return data.get("result")


def get_rate_service():
    global _rates_service
    if _rates_service is None:
        _rates_service = rates.RateService()
        _rates_service.bootstrap(background=True)
    return _rates_service


def base_url():
    return notifications.get_base_url("")


def webapp_url():
    """Возвращает только валидный HTTPS-URL Mini App; иначе пустую строку.

    Telegram отклоняет web_app-кнопку с 'Wrong HTTP URL', поэтому маски, кириллица,
    пробелы, http:// и адреса без домена сюда не попадают.
    """
    url = config.clean_https_url(config.WEBAPP_URL)
    if url:
        return url
    # Если задан только HTTPS-адрес сайта, Mini App открывается по /mini.
    base = config.clean_https_url(config.APP_BASE_URL)
    if base:
        return base if base.rstrip("/").endswith("/mini") else base + "/mini"
    return ""


# ---------------------------------------------------------------------------
# Клавиатуры и тексты
# ---------------------------------------------------------------------------

def launch_button():
    """Единственная кнопка запуска: Mini App, а без него — сайт."""
    app = webapp_url()
    if app:
        return {"text": "🚀 Открыть Mini App", "web_app": {"url": app}}
    base = config.clean_http_url(base_url())
    if base:
        return {"text": "🌐 Открыть сайт", "url": base}
    return None


def start_keyboard():
    """Клавиатура приветствия: ровно одна кнопка — открыть Mini App."""
    button = launch_button()
    return {"inline_keyboard": [[button]]} if button else None


def main_menu_keyboard(telegram_id=None, chat_id=None):
    # Обычным пользователям — только запуск Mini App, без лишних пунктов.
    if not bot_admin.is_admin(telegram_id, chat_id):
        return start_keyboard()
    # Администратору — полное меню с админкой.
    base = config.clean_http_url(base_url())
    app = webapp_url()
    keyboard = []
    if app:
        keyboard.append([{"text": "🚀 Открыть Mini App", "web_app": {"url": app}}])
    elif base:
        keyboard.append([{"text": "🌐 Открыть сайт", "url": base}])
    keyboard.append([
        {"text": "📈 Курсы", "callback_data": "rates"},
        {"text": "📋 Мои заявки", "callback_data": "orders"},
    ])
    row = [{"text": "❓ Помощь", "callback_data": "help"}]
    if base:
        row.append({"text": "📜 Правила", "url": base + "/rules"})
    keyboard.append(row)
    keyboard.append([{"text": "⚙️ Админка сделок", "callback_data": "a"}])
    return {"inline_keyboard": keyboard}


def welcome_text():
    return (
        f"👋 <b>Добро пожаловать в {esc(config.APP_NAME)}</b>\n\n"
        "Курс на экране. Сделка без лишних шагов.\n\n"
        "• <b>Mini App</b> — заявка, статусы и чат поддержки\n"
        "• <b>Этот бот</b> — уведомления по вашим заявкам\n"
        "• Каждая сделка проверяется администратором вручную\n\n"
        "Нажмите кнопку ниже, чтобы открыть Mini App."
    )


def help_text():
    return (
        "🛡 <b>Как проходит обмен</b>\n\n"
        "<b>1. Продать криптовалюту → получить фиат</b>\n"
        "Создайте заявку, переведите криптовалюту по адресу из неё, отправьте хэш транзакции "
        "и укажите банк с реквизитами для выплаты фиата.\n\n"
        "<b>2. Купить криптовалюту → оплатить фиатом</b>\n"
        "Создайте заявку и укажите кошелёк. Администратор пришлёт реквизиты для оплаты "
        "фиата. После оплаты прикрепите чек.\n\n"
        "<b>3. Обменять криптовалюту</b>\n"
        "Отдайте один актив и получите другой на свой кошелёк.\n\n"
        f"<b>Лимиты:</b> ${esc(pricing._plain(runtime_settings.get_min_order_usd()))} – ${esc(pricing._plain(runtime_settings.get_max_order_usd()))} за заявку.\n\n"
        "Если нужна помощь — откройте чат поддержки в Mini App."
    )


def rates_text(service=None):
    service = service or get_rate_service()
    snap = service.get_snapshot()
    payload = pricing.build_rates_payload(snap, runtime_settings.get_fee_percent())
    lines = [
        f"📈 <b>Курсы {esc(config.APP_NAME)}</b>",
        "Ниже курс сервиса по популярным парам.",
        "",
    ]
    for asset, fiat in POPULAR_PAIRS[:8]:
        pair = (payload.get("pairs", {}).get(asset) or {}).get(fiat)
        if not pair:
            continue
        lines.append(f"<b>{asset} → {fiat}</b>")
        lines.append(f"  Продать: {esc(pricing.format_rate(pair['sell_rate'], asset, fiat))}")
        lines.append(f"  Купить: {esc(pricing.format_rate(pair['buy_rate'], asset, fiat))}")
    lines += [
        "",
        f"Обновлено: {esc(database.format_local(snap.get('updated_at')))} (МСК)",
        "",
        "Точный расчёт суммы — в Mini App.",
    ]
    return "\n".join(lines)


def order_summary_text(order, with_actions=True):
    d = orders.decorate_order(order)
    icon = "🟢" if d["status"] == "completed" else "🔴" if d["status"] in ("rejected", "cancelled") else "🟡"
    send_code, receive_code = d["send_code"], d["receive_code"]
    lines = [
        f"<b>Заявка {esc(d['order_number'])}</b>",
        f"Статус: {icon} <b>{esc(d['status_label'])}</b>",
        f"Направление: {esc(d['direction_info'].get('short', d['direction']))}",
        f"Пара: {esc(d.get('pair_label') or (d['asset'] + ' → ' + (d['fiat'] or d.get('receive_asset') or '')))}",
        f"Вы отправляете: <b>{esc(pricing.format_amount(d['amount_send'], send_code))}</b>",
        f"Вы получаете: <b>{esc(pricing.format_amount(d['amount_receive'], receive_code))}</b>",
        f"Курс: {esc(pricing.format_rate(d['customer_rate'], d['asset'], d['fiat'] or d.get('receive_asset') or '', 6))}",
    ]
    if d["direction"] in ("sell", "swap"):
        if d["direction"] == "sell":
            lines.append(f"Банк: {esc(d['bank_name'])}")
        else:
            lines.append(f"Кошелёк: <code>{esc(d['payout_wallet'])}</code>")
        if d["status"] == "awaiting_tx" and d.get("deposit_address"):
            lines += ["", "Адрес для перевода:", f"<code>{esc(d['deposit_address'])}</code>"]
        if d.get("tx_hash"):
            lines.append(f"TxHash: <code>{esc(d['tx_hash'])}</code>")
    else:
        lines.append(f"Кошелёк: <code>{esc(d['payout_wallet'])}</code>")
        if d["status"] == "awaiting_fiat_payment":
            lines += [
                "",
                f"Оплатите: <b>{esc(pricing.format_amount(d.get('payment_amount') or d['amount_send'], d['fiat']))}</b>",
                f"Банк: {esc(d.get('payment_bank'))}",
                f"Получатель: {esc(d.get('payment_recipient'))}",
                f"Реквизиты: <code>{esc(d.get('payment_details'))}</code>",
            ]
            if d.get("payment_note"):
                lines.append(f"Комментарий: {esc(d['payment_note'])}")
        if d.get("payout_tx_hash"):
            lines.append(f"Хэш выплаты: <code>{esc(d['payout_tx_hash'])}</code>")
    if d.get("client_note"):
        lines += ["", f"💬 {esc(d['client_note'])}"]
    lines += ["", f"Создана: {esc(database.format_local(d['created_at']))} (МСК)"]
    return "\n".join(lines)


def order_keyboard(order):
    base = base_url()
    if not base:
        return None
    return {"inline_keyboard": [[{
        "text": "Открыть заявку",
        "url": f"{base}/order/{order['public_token']}",
    }]]}


def orders_keyboard(orders_list):
    base = base_url()
    keyboard = []
    for order in orders_list[:7]:
        label = f"{order['order_number']} · {STATUSES.get(order['status'], {}).get('short', order['status'])}"
        if base:
            keyboard.append([{"text": label, "url": f"{base}/order/{order['public_token']}"}])
        else:
            keyboard.append([{"text": label, "callback_data": f"ord:{order['public_token']}"}])
    return {"inline_keyboard": keyboard} if keyboard else None


def orders_text_and_keyboard(telegram_id):
    items = orders.get_orders_for_telegram(telegram_id, limit=7)
    if not items:
        text = (
            "📋 <b>Мои заявки</b>\n\n"
            "У вас пока нет заявок, привязанных к этому Telegram-аккаунту.\n"
            "Создайте заявку в Mini App или на сайте, а затем откройте её по ссылке из бота."
        )
        kb = main_menu_keyboard(telegram_id)
        return text, kb
    lines = ["📋 <b>Ваши последние заявки</b>", ""]
    for item in items:
        d = orders.decorate_order(item)
        send_code, receive_code = d["send_code"], d["receive_code"]
        lines.append(
            f"<b>{esc(d['order_number'])}</b> · {esc(d['status_label'])}\n"
            f"  {esc(pricing.format_amount(d['amount_send'], send_code))} → "
            f"{esc(pricing.format_amount(d['amount_receive'], receive_code))}\n"
            f"  {esc(database.format_local(d['created_at']))}"
        )
    lines += ["", "Нажмите на заявку, чтобы открыть её."]
    return "\n".join(lines), orders_keyboard(items)


# ---------------------------------------------------------------------------
# Обработка команд и callback-кнопок
# ---------------------------------------------------------------------------

def _reply(send_func, chat_id, text, reply_markup=None):
    return send_func(str(chat_id), text, reply_markup)


def _handle_start(send_func, chat_id, tg_id, payload, photo_func=None):
    if payload.startswith("ord_"):
        token = payload[4:]
        try:
            order = orders.link_order_to_telegram(token, tg_id)
        except orders.OrderError as exc:
            _reply(send_func, chat_id, f"⚠️ {esc(exc.message)}")
            return
        _reply(send_func, chat_id, "✅ Заявка привязана к вашему Telegram. Уведомления о статусах будут приходить сюда.\n\n"
               + order_summary_text(order), order_keyboard(order))
        return
    if payload.startswith("admin_"):
        code = payload[6:]
        expected = database.get_admin_link_code()
        if code and expected and hmac.compare_digest(code, expected):
            database.set_setting("telegram_admin_id", str(tg_id))
            # Ссылка одноразовая: после привязки выпускаем новый код, чтобы старая ссылка не сработала повторно.
            database.rotate_admin_link_code()
            text = (
                "✅ <b>Этот чат привязан как чат администратора.</b>\n\n"
                "Сюда будут приходить новые сделки, хэши, чеки и отмены.\n"
                "Управляйте заявками прямо в боте: /admin"
            )
            kb = notifications.admin_home_keyboard()
            _reply(send_func, chat_id, text, kb)
        else:
            _reply(send_func, chat_id, "⚠️ Код привязки недействителен или устарел. "
                                       "Возьмите новую ссылку в админке: Настройки → Telegram.")
        return
    keyboard = start_keyboard()
    text = welcome_text()
    # В «боевом» режиме приветствие приходит открыткой с логотипом; если фото не ушло — обычный текст.
    if photo_func is not None:
        try:
            photo_func(chat_id, str(BOT_BANNER_PATH), text, keyboard)
            return
        except (TelegramApiError, OSError) as exc:
            log.warning("Баннер приветствия не отправлен, отправляю текст: %s", exc)
    try:
        _reply(send_func, chat_id, text, keyboard)
    except TelegramApiError as exc:
        # Последний рубеж: если Telegram не принял клавиатуру/URL, приветствие всё равно дойдёт текстом.
        if keyboard:
            log.warning("Приветствие с клавиатурой отклонено (%s), отправляю без кнопок", exc)
            _reply(send_func, chat_id, text, None)
        else:
            raise


def handle_update(update, service=None, send=None, answer=None, send_file=None, photo=None):
    """Обрабатывает один update Telegram. Возвращает True, если ответ был отправлен."""
    send_func = send or send_message
    answer_func = answer or answer_callback
    file_func = send_file or send_document
    # Фото-приветствие используем только в реальном рантайме (или когда тест/вызывающий код передал photo явно).
    photo_func = photo if photo is not None else (send_photo if send is None else None)

    if "callback_query" in update:
        cq = update["callback_query"]
        tg_id = (cq.get("from") or {}).get("id")
        chat_id = ((cq.get("message") or {}).get("chat") or {}).get("id") or tg_id
        data = cq.get("data") or ""
        answer_func(cq.get("id", ""), "")
        if bot_admin.is_admin_callback(data):
            if not bot_admin.is_admin(tg_id, chat_id):
                _reply(send_func, chat_id, "⚠️ Админка доступна только администратору.")
            else:
                bot_admin.handle_callback(
                    data, send_func, chat_id, tg_id, service=service, send_file=file_func,
                )
            return True
        # Обычным пользователям — только Mini App, без дополнительных меню в боте.
        if not bot_admin.is_admin(tg_id, chat_id):
            _reply(send_func, chat_id, "Всё находится в Mini App — курсы, заявки и поддержка.", start_keyboard())
            return True
        if data == "rates":
            _reply(send_func, chat_id, rates_text(service), main_menu_keyboard(tg_id, chat_id))
        elif data == "orders":
            text, kb = orders_text_and_keyboard(tg_id)
            _reply(send_func, chat_id, text, kb)
        elif data == "help":
            _reply(send_func, chat_id, help_text(), main_menu_keyboard(tg_id, chat_id))
        elif data.startswith("ord:"):
            token = data[4:]
            order = orders.get_order_by_token(token)
            if not order or int(order.get("telegram_id") or 0) != int(tg_id or 0):
                _reply(send_func, chat_id, "⚠️ Заявка не найдена или привязана к другому аккаунту.")
            else:
                _reply(send_func, chat_id, order_summary_text(order), order_keyboard(order))
        else:
            _reply(send_func, chat_id, "Кнопка устарела. Откройте меню командой /start.")
        return True

    message = update.get("message") or update.get("edited_message")
    if not message:
        return False
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    tg_id = (message.get("from") or {}).get("id") or chat_id
    is_admin = bot_admin.is_admin(tg_id, chat_id)
    if chat.get("type") != "private" and not is_admin:
        return False
    text = (message.get("text") or "").strip()
    if not is_admin:
        parts = text.split()
        command = parts[0].split("@")[0].lower() if parts else ""
        payload = parts[1] if len(parts) > 1 else ""
        if command == "/start":
            _handle_start(send_func, chat_id, tg_id, payload, photo_func=photo_func)
        else:
            # Любое сообщение/команда обычного пользователя — только приветствие и одна кнопка Mini App.
            _reply(send_func, chat_id, welcome_text(), start_keyboard())
        return True
    if is_admin and text and not text.startswith("/"):
        if bot_admin.handle_text(text, send_func, chat_id, tg_id):
            return True
        if chat.get("type") != "private":
            return True
        _reply(send_func, chat_id, "Выберите действие в меню, откройте Mini App или /admin.",
               main_menu_keyboard(tg_id, chat_id))
        return True
    if is_admin and text in ("/skip", "/cancel"):
        bot_admin.handle_text(text, send_func, chat_id, tg_id)
        return True
    if not text.startswith("/"):
        _reply(send_func, chat_id, "Выберите действие в меню или откройте Mini App.",
               main_menu_keyboard(tg_id, chat_id))
        return True

    parts = text.split()
    command = parts[0].split("@")[0].lower()
    payload = parts[1] if len(parts) > 1 else ""

    if command == "/start":
        _handle_start(send_func, chat_id, tg_id, payload, photo_func=photo_func)
        if is_admin and not payload:
            bot_admin.show_home(send_func, chat_id, tg_id)
    elif command == "/admin":
        if not is_admin:
            _reply(send_func, chat_id, "⚠️ Команда /admin доступна только администратору.")
        else:
            bot_admin.show_home(send_func, chat_id, tg_id)
    elif command == "/logs":
        if not is_admin:
            _reply(send_func, chat_id, "⚠️ Команда /logs доступна только администратору.")
        else:
            bot_admin.show_logs(send_func, chat_id)
    elif command == "/rates":
        _reply(send_func, chat_id, rates_text(service), main_menu_keyboard(tg_id, chat_id))
    elif command == "/orders":
        text_out, kb = orders_text_and_keyboard(tg_id)
        _reply(send_func, chat_id, text_out, kb)
    elif command in ("/help", "/rules"):
        _reply(send_func, chat_id, help_text(), main_menu_keyboard(tg_id, chat_id))
    else:
        hint = "Неизвестная команда. Доступны: /start, /rates, /orders, /help."
        if is_admin:
            hint = "Неизвестная команда. Доступны: /start, /rates, /orders, /help, /admin, /logs."
        _reply(send_func, chat_id, hint, main_menu_keyboard(tg_id, chat_id))
    return True


# ---------------------------------------------------------------------------
# Фоновая отправка очереди уведомлений
# ---------------------------------------------------------------------------

class NotificationWorker(threading.Thread):
    def __init__(self, stop_event, interval=1.5, sender=None):
        super().__init__(name="shadow-notifications", daemon=True)
        self.stop_event = stop_event
        self.interval = interval
        self.sender = sender or send_message

    def run(self):
        while not self.stop_event.is_set():
            try:
                notifications.process_pending_notifications(self.sender, limit=20, logger=log)
            except Exception:  # noqa: BLE001
                log.exception("Ошибка в обработчике очереди уведомлений")
            self.stop_event.wait(self.interval)


# ---------------------------------------------------------------------------
# Запуск
# ---------------------------------------------------------------------------

def setup_bot():
    try:
        # У пользователей нет списка команд и лишних кнопок: только меню-кнопка «Открыть Mini App».
        api_call("setMyCommands", {"commands": []}, timeout=15)
        app = webapp_url()
        if app:
            api_call("setChatMenuButton", {
                "menu_button": {"type": "web_app", "text": "Открыть Mini App", "web_app": {"url": app}}
            }, timeout=15)
            log.info("Меню-кнопка Mini App установлена: %s", app)
        else:
            raw = (config.WEBAPP_URL or config.APP_BASE_URL or "").strip()
            if raw:
                log.warning(
                    "Mini App недоступен: WEBAPP_URL/APP_BASE_URL не являются корректным HTTPS-адресом "
                    "(нужен ASCII-адрес вида https://domain.tld/mini без пробелов, масок и кириллицы). "
                    "Кнопка Mini App отключена."
                )
            else:
                log.warning(
                    "Mini App недоступен: задайте WEBAPP_URL=https://<домен>/mini "
                    "или APP_BASE_URL=https://<домен> — кнопка Mini App не устанавливается."
                )
    except TelegramApiError as exc:
        log.warning("Не удалось настроить меню бота: %s", exc)


def run_bot():
    if not config.BOT_TOKEN:
        print("BOT_TOKEN не задан. Укажите токен от @BotFather в файле .env и повторите запуск.")
        return 1
    database.configure()
    database.init_db()
    try:
        me = api_call("getMe", timeout=15)
    except TelegramApiError as exc:
        print(f"Не удалось авторизоваться в Telegram Bot API: {exc}")
        return 1
    log.info("Бот запущен: @%s (%s)", me.get("username", "?"), me.get("id"))
    setup_bot()
    service = get_rate_service()
    stop_event = threading.Event()
    worker = NotificationWorker(stop_event)
    worker.start()
    offset = 0
    log.info("Слушаем обновления (long polling). Для остановки нажмите Ctrl+C.")
    try:
        while not stop_event.is_set():
            try:
                updates = api_call("getUpdates", {
                    "offset": offset, "timeout": 20,
                    "allowed_updates": ["message", "callback_query"],
                }, timeout=35)
            except TelegramApiError as exc:
                log.warning("getUpdates: %s", exc)
                time.sleep(3)
                continue
            except KeyboardInterrupt:
                break
            for upd in updates or []:
                try:
                    offset = max(offset, int(upd.get("update_id", 0)) + 1)
                    handle_update(upd, service=service)
                except Exception:  # noqa: BLE001
                    log.exception("Ошибка обработки update_id=%s", upd.get("update_id"))
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        log.info("Бот остановлен.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=f"Telegram-бот {config.APP_NAME}")
    parser.add_argument("--check", action="store_true", help="проверить BOT_TOKEN через getMe и выйти")
    args = parser.parse_args()
    if args.check:
        if not config.BOT_TOKEN:
            print("BOT_TOKEN не задан.")
            return 1
        try:
            me = api_call("getMe", timeout=15)
            print(f"OK: @{me.get('username')} (id {me.get('id')})")
            return 0
        except TelegramApiError as exc:
            print(f"Ошибка: {exc}")
            return 1
    return run_bot()


if __name__ == "__main__":
    sys.exit(main())
