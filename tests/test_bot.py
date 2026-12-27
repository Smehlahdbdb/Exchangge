# -*- coding: utf-8 -*-
"""Тесты Telegram-бота: команды, callback-кнопки, deep-link и Telegram API."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bot
import bot_admin
import config
import database
import notifications
import orders
import rates

try:
    from .helpers import USDT_TRC20_WALLET, fixture_snapshot
except ImportError:
    from helpers import USDT_TRC20_WALLET, fixture_snapshot

TG_ID = 777001
OTHER_ID = 777002
SITE = "https://shadow.example"


class FakeResponse:
    def __init__(self, status_code=200, data=None, json_error=False):
        self.status_code = status_code
        self._data = data
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("not json")
        return self._data


class BotTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="shadow-bot-"))
        database.configure(instance_dir=str(self.tmp))
        database.init_db("admin", "test-admin-pass")
        for attr in ("APP_BASE_URL", "WEBAPP_URL", "ADMIN_TELEGRAM_ID", "BOT_TOKEN", "BOT_USERNAME"):
            patcher = mock.patch.object(config, attr, "")
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.snapshot = fixture_snapshot()
        self.service = rates.StaticRateService(self.snapshot)
        self.sent = []
        self.answers = []
        self.counter = 0

    def send(self, chat_id, text, markup=None):
        self.counter += 1
        self.sent.append({"chat_id": str(chat_id), "text": text, "markup": markup})
        return {"message_id": self.counter}

    def answer(self, callback_id, text=""):
        self.answers.append((callback_id, text))

    def handle(self, update):
        return bot.handle_update(update, service=self.service, send=self.send, answer=self.answer)

    def message(self, text, user_id=TG_ID, chat_id=None, chat_type="private"):
        return {
            "update_id": 1,
            "message": {
                "message_id": 10,
                "chat": {"id": chat_id if chat_id is not None else user_id, "type": chat_type},
                "from": {"id": user_id, "first_name": "Тест", "username": "tester"},
                "text": text,
            },
        }

    def callback(self, data, user_id=TG_ID, chat_id=None):
        msg = {"message_id": 5, "chat": {"id": chat_id if chat_id is not None else user_id, "type": "private"}}
        return {"update_id": 2, "callback_query": {"id": "cb-1", "from": {"id": user_id}, "message": msg, "data": data}}

    def make_sell_order(self, **overrides):
        data = {
            "direction": "sell", "asset": "USDT", "fiat": "RUB", "network": "TRC20", "amount": "100",
            "accept_terms": "1", "accept_rules": "1",
            "customer_name": "Иван Тестов", "contact_telegram": "@ivan_test",
            "bank_name": "Сбербанк", "payout_recipient": "Иван Тестов",
            "payout_details": "2202 2000 0000 0001",
        }
        data.update(overrides)
        return orders.create_order(data, self.snapshot)

    def make_buy_order(self, **overrides):
        data = {
            "direction": "buy", "asset": "USDT", "fiat": "RUB", "network": "TRC20", "amount": "7920",
            "accept_terms": "1", "accept_rules": "1",
            "customer_name": "Пётр Покупатель", "contact_email": "petr@example.com",
            "payout_wallet": USDT_TRC20_WALLET, "payer_bank": "Т-Банк", "payer_name": "Пётр Покупатель",
        }
        data.update(overrides)
        return orders.create_order(data, self.snapshot)


class BotCommandsTest(BotTestCase):
    def test_start_welcome(self):
        with mock.patch.object(config, "APP_BASE_URL", SITE):
            self.assertTrue(self.handle(self.message("/start")))
        self.assertEqual(len(self.sent), 1)
        msg = self.sent[0]
        self.assertEqual(msg["chat_id"], str(TG_ID))
        self.assertIn("Добро пожаловать в SilentSink Swap", msg["text"])
        self.assertIn("Курс на экране", msg["text"])
        kb = msg["markup"]["inline_keyboard"]
        self.assertEqual(len(kb), 1)
        self.assertEqual(len(kb[0]), 1)
        btn = kb[0][0]
        self.assertEqual(btn["text"], "🚀 Открыть Mini App")
        self.assertEqual(btn["web_app"]["url"], SITE + "/mini")
        self.assertNotIn("callback_data", btn)
        self.assertNotIn("url", btn)

    def test_start_without_urls_has_no_extra_buttons(self):
        self.handle(self.message("/start"))
        self.assertIsNone(self.sent[0]["markup"])

    def test_start_photo_banner(self):
        photos = []

        def fake_photo(chat_id, path, caption="", reply_markup=None):
            photos.append({"chat_id": str(chat_id), "path": path, "caption": caption, "markup": reply_markup})
            return {"message_id": 90}

        update = self.message("/start")
        with mock.patch.object(config, "APP_BASE_URL", SITE):
            self.assertTrue(bot.handle_update(update, service=self.service, send=self.send,
                                              answer=self.answer, photo=fake_photo))
        self.assertEqual(self.sent, [])
        self.assertEqual(len(photos), 1)
        self.assertEqual(photos[0]["chat_id"], str(TG_ID))
        self.assertEqual(photos[0]["path"], str(bot.BOT_BANNER_PATH))
        self.assertTrue(bot.BOT_BANNER_PATH.exists())
        self.assertTrue(photos[0]["path"].endswith("bot-banner.png"))
        self.assertIn("Добро пожаловать в SilentSink Swap", photos[0]["caption"])
        self.assertIn("Курс на экране", photos[0]["caption"])
        kb = photos[0]["markup"]["inline_keyboard"]
        self.assertEqual(kb, [[{"text": "🚀 Открыть Mini App", "web_app": {"url": SITE + "/mini"}}]])

    def test_start_uses_photo_in_runtime_mode(self):
        # Без внедрённого send (как в run_bot) приветствие уходит фотографией, а не текстом.
        with mock.patch("bot.send_photo", return_value={"message_id": 91}) as photo_send, \
                mock.patch("bot.send_message") as text_send:
            self.assertTrue(bot.handle_update(self.message("/start"), service=self.service, answer=self.answer))
        self.assertEqual(photo_send.call_count, 1)
        self.assertEqual(text_send.call_count, 0)
        args = photo_send.call_args[0]
        self.assertEqual(args[1], str(bot.BOT_BANNER_PATH))

    def test_start_photo_failure_falls_back_to_text(self):
        def broken_photo(*args, **kwargs):
            raise bot.TelegramApiError("sendPhoto: fail")

        update = self.message("/start")
        with mock.patch.object(config, "APP_BASE_URL", SITE):
            self.assertTrue(bot.handle_update(update, service=self.service, send=self.send,
                                              answer=self.answer, photo=broken_photo))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Добро пожаловать в SilentSink Swap", self.sent[0]["text"])
        self.assertEqual(self.sent[0]["markup"],
                         {"inline_keyboard": [[{"text": "🚀 Открыть Mini App", "web_app": {"url": SITE + "/mini"}}]]})

    def test_custom_app_name_in_bot_texts(self):
        with mock.patch.object(config, "APP_NAME", "Nova Exchange"):
            self.handle(self.message("/start"))
            self.assertIn("Добро пожаловать в Nova Exchange", self.sent[-1]["text"])
            self.handle(self.callback("rates"))
            self.assertIn("Курсы Nova Exchange", self.sent[-1]["text"])
            self.assertIn("Админка Nova Exchange", bot_admin.home_text())
            self.assertNotIn("SilentSink Swap", self.sent[-1]["text"])
            order = self.make_sell_order()
            notice = notifications.user_status_text(order, "completed")
            self.assertIn("Заявка завершена", notice)
            self.assertTrue(notice.endswith("— Nova Exchange"), notice)

    def test_start_with_command_at_bot(self):
        self.handle(self.message("/start@shadow_test_bot"))
        self.assertIn("Добро пожаловать", self.sent[0]["text"])

    def test_menu_with_site_and_webapp_urls(self):
        # Пользователю — только одна кнопка открытия Mini App.
        with mock.patch.object(config, "APP_BASE_URL", SITE), mock.patch.object(config, "WEBAPP_URL", ""):
            kb = bot.main_menu_keyboard()["inline_keyboard"]
        self.assertEqual(kb, [[{"text": "🚀 Открыть Mini App", "web_app": {"url": SITE + "/mini"}}]])

        with mock.patch.object(config, "APP_BASE_URL", SITE), \
                mock.patch.object(config, "WEBAPP_URL", "https://shadow.example/mini"):
            kb = bot.main_menu_keyboard()["inline_keyboard"]
        self.assertEqual(kb, [[{"text": "🚀 Открыть Mini App",
                                 "web_app": {"url": "https://shadow.example/mini"}}]])

        # Не-HTTPS WEBAPP_URL не используется для web_app; без HTTPS остаётся одна кнопка на сайт.
        with mock.patch.object(config, "APP_BASE_URL", ""), \
                mock.patch.object(config, "WEBAPP_URL", "http://shadow.example/mini"):
            kb = bot.main_menu_keyboard()["inline_keyboard"]
        self.assertEqual(kb, [[{"text": "🌐 Открыть сайт", "url": "http://shadow.example/mini"}]])

        # Без адресов клавиатуры нет — лишних кнопок тоже.
        with mock.patch.object(config, "APP_BASE_URL", ""), mock.patch.object(config, "WEBAPP_URL", ""):
            self.assertIsNone(bot.main_menu_keyboard())

    def test_admin_menu_keeps_full_controls(self):
        database.set_setting("telegram_admin_id", str(TG_ID))
        with mock.patch.object(config, "APP_BASE_URL", SITE), \
                mock.patch.object(config, "WEBAPP_URL", "https://shadow.example/mini"):
            user_kb = bot.main_menu_keyboard(OTHER_ID)["inline_keyboard"]
            admin_kb = bot.main_menu_keyboard(TG_ID)["inline_keyboard"]
        self.assertEqual(len(user_kb), 1)
        self.assertEqual(len(user_kb[0]), 1)
        callbacks = [btn.get("callback_data") for row in admin_kb for btn in row if btn.get("callback_data")]
        self.assertIn("rates", callbacks)
        self.assertIn("orders", callbacks)
        self.assertIn("help", callbacks)
        self.assertIn("a", callbacks)
        self.assertEqual(admin_kb[0][0]["web_app"]["url"], "https://shadow.example/mini")

    def test_rates_command(self):
        with mock.patch.object(config, "APP_BASE_URL", SITE):
            self.handle(self.message("/rates"))
        text = self.sent[0]["text"]
        self.assertIn("Курсы SilentSink Swap", text)
        self.assertIn("USDT → RUB", text)
        self.assertIn("Продать:", text)
        self.assertIn("Купить:", text)
        self.assertIn("Обновлено:", text)
        self.assertIn("85,5", text)
        self.assertNotIn("Google Finance", text)
        self.assertNotIn("12%", text)
        self.assertEqual(self.sent[0]["markup"],
                         {"inline_keyboard": [[{"text": "🚀 Открыть Mini App", "web_app": {"url": SITE + "/mini"}}]]})

    def test_rates_text_shows_actual_source(self):
        snap = rates.build_snapshot(
            {code: {"value": "90", "source": "fallback", "via": "open.er-api.com"} for code in rates.FIAT_CODES},
            {asset: {"value": "1", "source": "fallback", "via": "CoinGecko"} for asset in rates.CRYPTO_CODES},
            mode="fallback",
        )
        text = bot.rates_text(rates.StaticRateService(snap))
        self.assertIn("USDT → RUB", text)
        self.assertNotIn("Google Finance", text)

    def test_orders_command_empty_and_filled(self):
        with mock.patch.object(config, "APP_BASE_URL", SITE):
            self.handle(self.message("/orders"))
        self.assertIn("нет заявок", self.sent[0]["text"])
        self.assertEqual(self.sent[0]["markup"],
                         {"inline_keyboard": [[{"text": "🚀 Открыть Mini App", "web_app": {"url": SITE + "/mini"}}]]})

        order = self.make_sell_order()
        orders.link_order_to_telegram(order["public_token"], TG_ID)
        self.handle(self.message("/orders"))
        text = self.sent[-1]["text"]
        self.assertIn("Ваши последние заявки", text)
        self.assertIn(order["order_number"], text)
        self.assertIn("100 USDT", text)
        with mock.patch.object(config, "APP_BASE_URL", SITE):
            text2, kb = bot.orders_text_and_keyboard(TG_ID)
        self.assertIn(order["order_number"], text2)
        self.assertEqual(kb["inline_keyboard"][0][0]["url"], f"{SITE}/order/{order['public_token']}")
        # У другого пользователя заявок нет.
        text_other, _ = bot.orders_text_and_keyboard(OTHER_ID)
        self.assertIn("нет заявок", text_other)

    def test_help_and_unknown(self):
        self.handle(self.message("/help"))
        self.assertIn("Как проходит обмен", self.sent[-1]["text"])
        self.assertIn("Продать криптовалюту", self.sent[-1]["text"])
        self.handle(self.message("/rules"))
        self.assertIn("Как проходит обмен", self.sent[-1]["text"])
        self.handle(self.message("/unknown"))
        self.assertIn("Неизвестная команда", self.sent[-1]["text"])
        self.handle(self.message("просто текст"))
        self.assertIn("Выберите действие", self.sent[-1]["text"])
        self.handle(self.message("/rates@shadow_test_bot"))
        self.assertIn("Курсы SilentSink Swap", self.sent[-1]["text"])

    def test_group_and_empty_updates_ignored(self):
        self.assertFalse(self.handle(self.message("/start", chat_type="group", chat_id=-100500)))
        self.assertEqual(self.sent, [])
        self.assertFalse(self.handle({"update_id": 3, "channel_post": {"text": "x"}}))
        self.assertFalse(self.handle({"update_id": 4}))
        self.assertEqual(self.sent, [])

    def test_edited_message_handled(self):
        upd = self.message("/help")
        upd = {"update_id": 5, "edited_message": upd["message"]}
        self.assertTrue(self.handle(upd))
        self.assertIn("Как проходит обмен", self.sent[0]["text"])

    def test_invalid_webapp_url_is_not_sent_to_telegram(self):
        bad_values = (
            "••••", "https://", "http://shadow.example/mini", "https://ваш-домен/mini",
            "https://bad host/mini", "https://localhost/mini", "https://-bad.example/mini",
            "https://user:pass@shadow.example/mini",
        )
        for bad in bad_values:
            with self.subTest(bad=bad):
                with mock.patch.object(config, "WEBAPP_URL", bad), mock.patch.object(config, "APP_BASE_URL", ""):
                    self.assertEqual(bot.webapp_url(), "")
                    kb = bot.main_menu_keyboard()
                    if kb:
                        for row in kb["inline_keyboard"]:
                            for btn in row:
                                self.assertNotIn("web_app", btn)
                    self.handle(self.message("/start"))
                    self.assertIn("Добро пожаловать в SilentSink Swap", self.sent[-1]["text"])
                    markup = self.sent[-1]["markup"]
                    if markup:
                        for row in markup["inline_keyboard"]:
                            for btn in row:
                                self.assertNotIn("web_app", btn)
                    else:
                        self.assertIsNone(markup)

    def test_webapp_url_is_normalized_and_base_fallback_works(self):
        with mock.patch.object(config, "WEBAPP_URL", ' "https://silentsink.example/mini/" '), \
                mock.patch.object(config, "APP_BASE_URL", ""):
            self.assertEqual(bot.webapp_url(), "https://silentsink.example/mini")
            kb = bot.main_menu_keyboard()["inline_keyboard"]
            self.assertEqual(kb, [[{"text": "🚀 Открыть Mini App",
                                    "web_app": {"url": "https://silentsink.example/mini"}}]])
        with mock.patch.object(config, "WEBAPP_URL", "••••"), \
                mock.patch.object(config, "APP_BASE_URL", "https://silentsink.example/"):
            self.assertEqual(bot.webapp_url(), "https://silentsink.example/mini")

    def test_start_retries_without_keyboard_when_url_rejected(self):
        sent = []

        def send(chat_id, text, markup=None):
            if markup is not None:
                raise bot.TelegramApiError(
                    "Bad Request: inline keyboard button Web App URL 'bad' is invalid: Wrong HTTP URL"
                )
            sent.append({"chat_id": str(chat_id), "text": text, "markup": markup})
            return {"message_id": 1}

        def broken_photo(*args, **kwargs):
            raise bot.TelegramApiError("sendPhoto: fail")

        with mock.patch.object(config, "APP_BASE_URL", SITE):
            self.assertTrue(bot.handle_update(self.message("/start"), service=self.service, send=send,
                                              answer=self.answer, photo=broken_photo))
        self.assertEqual(len(sent), 1)
        self.assertIsNone(sent[0]["markup"])
        self.assertIn("Добро пожаловать в SilentSink Swap", sent[0]["text"])


class BotDeepLinkTest(BotTestCase):
    def test_ord_deeplink_links_and_shows_summary(self):
        order = self.make_sell_order()
        token = order["public_token"]
        with mock.patch.object(config, "APP_BASE_URL", SITE):
            self.handle(self.message("/start ord_" + token))
        self.assertEqual(len(self.sent), 1)
        text = self.sent[0]["text"]
        self.assertIn("Заявка привязана к вашему Telegram", text)
        self.assertIn(order["order_number"], text)
        self.assertIn("100 USDT", text)
        self.assertIn("8\u00a0550 ₽", text)
        self.assertIn("Ждём адрес от администратора", text)
        self.assertEqual(orders.get_order_by_token(token)["telegram_id"], TG_ID)
        # Кнопка ведёт на публичную страницу заявки.
        self.assertEqual(self.sent[0]["markup"]["inline_keyboard"][0][0]["url"], f"{SITE}/order/{token}")

        # Другой пользователь не может перехватить заявку.
        self.handle(self.message("/start ord_" + token, user_id=OTHER_ID))
        self.assertIn("уже привязана к другому", self.sent[-1]["text"])
        self.assertEqual(orders.get_order_by_token(token)["telegram_id"], TG_ID)

        # Несуществующая заявка.
        self.handle(self.message("/start ord_missing-token"))
        self.assertIn("не найдена", self.sent[-1]["text"])

    def test_address_assignment_notifies_linked_user(self):
        order = self.make_sell_order()
        token = order["public_token"]
        self.handle(self.message("/start ord_" + token))
        database.set_setting("telegram_admin_id", "999000111")
        orders.admin_set_address(order["id"], USDT_TRC20_WALLET)
        with database.db_session() as conn:
            rows = conn.execute(
                "SELECT * FROM notifications WHERE chat_id = ? ORDER BY id", (str(TG_ID),)
            ).fetchall()
        self.assertEqual(len(rows), 1)
        text = rows[0]["text"]
        self.assertIn("Адрес для перевода готов", text)
        self.assertIn(USDT_TRC20_WALLET, text)
        self.assertIn("100 USDT", text)
        self.assertIn("USDT TRC20", text)

    def test_order_summary_shows_deposit_address_and_buy_requisites(self):
        self.make_sell_order()
        sell = self.make_sell_order()
        sell = orders.admin_set_address(sell["id"], USDT_TRC20_WALLET)
        text = bot.order_summary_text(sell)
        self.assertIn("Адрес для перевода:", text)
        self.assertIn(USDT_TRC20_WALLET, text)
        self.assertIn("8\u00a0550 ₽", text)

        buy = self.make_buy_order()
        buy = orders.admin_set_requisites(buy["id"], {
            "payment_bank": "Сбербанк", "payment_recipient": "SilentSink Swap",
            "payment_details": "2202 2000 0000 1234", "payment_note": "Комментарий",
        })
        text = bot.order_summary_text(buy)
        self.assertIn("Оплатите:", text)
        self.assertIn("7\u00a0920 ₽", text)
        self.assertIn("Сбербанк", text)
        self.assertIn("SilentSink Swap", text)
        self.assertIn("2202 2000 0000 1234", text)
        self.assertIn("Комментарий", text)
        self.assertIn(USDT_TRC20_WALLET, text)
        self.assertIn("83,6 USDT", text)

    def test_admin_deeplink_binds_chat(self):
        code = database.get_admin_link_code()
        self.assertTrue(code)
        with mock.patch.object(config, "APP_BASE_URL", SITE):
            self.handle(self.message("/start admin_" + code, user_id=555000, chat_id=555000))
        text = self.sent[-1]["text"]
        self.assertIn("привязан как чат администратора", text)
        self.assertEqual(database.get_setting("telegram_admin_id"), "555000")
        self.assertEqual(database.get_admin_chat_id(), "555000")
        callbacks = [btn.get("callback_data") for row in self.sent[-1]["markup"]["inline_keyboard"] for btn in row]
        self.assertIn("al:attention:0", callbacks)
        self.assertIn("lg", callbacks)

        # Неверный код не меняет привязку.
        self.handle(self.message("/start admin_wrong-code", user_id=666000, chat_id=666000))
        self.assertIn("недействителен", self.sent[-1]["text"])
        self.assertEqual(database.get_setting("telegram_admin_id"), "555000")

        # Пустой код.
        self.handle(self.message("/start admin_", user_id=666000, chat_id=666000))
        self.assertIn("недействителен", self.sent[-1]["text"])

    def test_admin_binding_overrides_env_and_new_orders_notify_chat(self):
        code = database.get_admin_link_code()
        self.handle(self.message("/start admin_" + code, user_id=555000, chat_id=555000))
        self.make_sell_order()
        with database.db_session() as conn:
            rows = conn.execute("SELECT * FROM notifications WHERE chat_id = '555000'").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertIn("Новая заявка", rows[0]["text"])
        self.assertIn("Нужно назначить адрес", rows[0]["text"])


class BotCallbackTest(BotTestCase):
    def test_callbacks_rates_orders_help(self):
        self.handle(self.callback("rates"))
        self.assertEqual(self.answers, [("cb-1", "")])
        self.assertIn("Курсы SilentSink Swap", self.sent[0]["text"])
        self.assertEqual(self.sent[0]["chat_id"], str(TG_ID))

        self.handle(self.callback("orders"))
        self.assertIn("нет заявок", self.sent[-1]["text"])
        self.handle(self.callback("help"))
        self.assertIn("Как проходит обмен", self.sent[-1]["text"])
        self.handle(self.callback("obsolete"))
        self.assertIn("Кнопка устарела", self.sent[-1]["text"])
        # answerCallbackQuery вызван для каждой кнопки.
        self.assertEqual(len(self.answers), 4)

    def test_callback_without_message_chat_uses_user_id(self):
        upd = self.callback("help")
        del upd["callback_query"]["message"]
        self.handle(upd)
        self.assertEqual(self.sent[0]["chat_id"], str(TG_ID))

    def test_callback_order_button_checks_owner(self):
        order = self.make_sell_order()
        token = order["public_token"]
        # Заявка не привязана → кнопка не показывает детали.
        self.handle(self.callback("ord:" + token))
        self.assertIn("не найдена или привязана к другому", self.sent[-1]["text"])
        orders.link_order_to_telegram(token, TG_ID)
        with mock.patch.object(config, "APP_BASE_URL", SITE):
            self.handle(self.callback("ord:" + token))
        self.assertIn(order["order_number"], self.sent[-1]["text"])
        self.assertEqual(self.sent[-1]["markup"]["inline_keyboard"][0][0]["url"], f"{SITE}/order/{token}")
        # Другому пользователю — отказ.
        self.handle(self.callback("ord:" + token, user_id=OTHER_ID))
        self.assertIn("не найдена или привязана к другому", self.sent[-1]["text"])

    def test_orders_keyboard_without_base_uses_callback(self):
        order = self.make_sell_order()
        orders.link_order_to_telegram(order["public_token"], TG_ID)
        text, kb = bot.orders_text_and_keyboard(TG_ID)
        self.assertIn(order["order_number"], text)
        self.assertEqual(kb["inline_keyboard"][0][0]["callback_data"], "ord:" + order["public_token"])
        self.assertEqual(bot.order_keyboard(order), None)
        # Кнопка из callback-режима открывает заявку.
        self.handle(self.callback("ord:" + order["public_token"]))
        self.assertIn(order["order_number"], self.sent[-1]["text"])


class BotApiTest(BotTestCase):
    def test_api_call_success(self):
        resp = FakeResponse(200, {"ok": True, "result": {"id": 42, "username": "my_bot"}})
        with mock.patch("bot.requests.post", return_value=resp) as post:
            result = bot.api_call("getMe", timeout=5, token="123:ABC")
        self.assertEqual(result, {"id": 42, "username": "my_bot"})
        self.assertIn("https://api.telegram.org/bot123:ABC/getMe", post.call_args[0][0])
        self.assertEqual(post.call_args[1]["timeout"], 5)

    def test_api_call_errors(self):
        with mock.patch("bot.requests.post", return_value=FakeResponse(400, {"ok": False, "description": "Bad Request: chat not found"})):
            with self.assertRaises(bot.TelegramApiError) as ctx:
                bot.api_call("sendMessage", {}, token="123:ABC")
        self.assertIn("chat not found", str(ctx.exception))
        with mock.patch("bot.requests.post", return_value=FakeResponse(502, None, json_error=True)):
            with self.assertRaises(bot.TelegramApiError):
                bot.api_call("getMe", token="123:ABC")
        with mock.patch("bot.requests.post", side_effect=bot.requests.ConnectionError("offline")):
            with self.assertRaises(bot.TelegramApiError) as ctx:
                bot.api_call("getMe", token="123:ABC")
        self.assertIn("недоступна", str(ctx.exception))
        with self.assertRaises(bot.TelegramApiError) as ctx:
            bot.api_call("getMe", token="")
        self.assertIn("BOT_TOKEN", str(ctx.exception))

    def test_send_message_payload(self):
        resp = FakeResponse(200, {"ok": True, "result": {"message_id": 77}})
        with mock.patch("bot.requests.post", return_value=resp) as post:
            result = bot.send_message(12345, "<b>Привет</b>", {"inline_keyboard": []}, token="123:ABC")
        self.assertEqual(result["message_id"], 77)
        payload = post.call_args[1]["json"]
        self.assertEqual(payload["chat_id"], "12345")
        self.assertEqual(payload["text"], "<b>Привет</b>")
        self.assertEqual(payload["parse_mode"], "HTML")
        self.assertTrue(payload["disable_web_page_preview"])
        self.assertEqual(payload["reply_markup"], {"inline_keyboard": []})
        # Без клавиатуры параметр не передаётся.
        with mock.patch("bot.requests.post", return_value=resp) as post:
            bot.send_message(12345, "текст", token="123:ABC")
        self.assertNotIn("reply_markup", post.call_args[1]["json"])

    def test_send_photo_payload(self):
        resp = FakeResponse(200, {"ok": True, "result": {"message_id": 78}})
        markup = {"inline_keyboard": [[{"text": "Курсы", "callback_data": "rates"}]]}
        with mock.patch("bot.requests.post", return_value=resp) as post:
            result = bot.send_photo(12345, str(bot.BOT_BANNER_PATH), "<b>Привет</b>", markup, token="123:ABC")
        self.assertEqual(result["message_id"], 78)
        url = post.call_args[0][0]
        self.assertTrue(url.endswith("/bot123:ABC/sendPhoto"))
        data = post.call_args[1]["data"]
        self.assertEqual(data["chat_id"], "12345")
        self.assertEqual(data["caption"], "<b>Привет</b>")
        self.assertEqual(data["parse_mode"], "HTML")
        self.assertEqual(json.loads(data["reply_markup"]), markup)
        self.assertIn("photo", post.call_args[1]["files"])
        self.assertEqual(post.call_args[1]["timeout"], 60)

        with mock.patch("bot.requests.post", return_value=resp) as post:
            bot.send_photo(12345, str(bot.BOT_BANNER_PATH), "без кнопок", token="123:ABC")
        self.assertNotIn("reply_markup", post.call_args[1]["data"])

        with mock.patch("bot.requests.post", return_value=FakeResponse(400, {"ok": False, "description": "Bad Request: photo invalid"})):
            with self.assertRaises(bot.TelegramApiError) as ctx:
                bot.send_photo(12345, str(bot.BOT_BANNER_PATH), token="123:ABC")
        self.assertIn("photo invalid", str(ctx.exception))

    def test_answer_callback_swallows_errors(self):
        with mock.patch("bot.api_call", side_effect=bot.TelegramApiError("fail")) as call:
            bot.answer_callback("cb-1", "ok")
        call.assert_called_once()
        self.assertEqual(call.call_args[0][0], "answerCallbackQuery")
        self.assertEqual(call.call_args[0][1]["callback_query_id"], "cb-1")

    def test_setup_bot_commands_and_menu(self):
        calls = []

        def fake_api(method, params=None, timeout=35, token=None):
            calls.append((method, params))
            return True

        with mock.patch("bot.api_call", side_effect=fake_api), \
                mock.patch.object(config, "APP_BASE_URL", SITE), \
                mock.patch.object(config, "WEBAPP_URL", "https://shadow.example/mini"):
            bot.setup_bot()
        methods = [c[0] for c in calls]
        self.assertEqual(methods, ["setMyCommands", "setChatMenuButton"])
        commands = [c["command"] for c in calls[0][1]["commands"]]
        self.assertEqual(commands, ["start", "rates", "orders", "help", "admin", "logs"])
        menu = calls[1][1]["menu_button"]
        self.assertEqual(menu["type"], "web_app")
        self.assertEqual(menu["web_app"]["url"], "https://shadow.example/mini")

        calls.clear()
        with mock.patch("bot.api_call", side_effect=fake_api), mock.patch.object(config, "WEBAPP_URL", ""):
            bot.setup_bot()
        self.assertEqual([c[0] for c in calls], ["setMyCommands"])

        # Ошибки Telegram API не роняют запуск.
        with mock.patch("bot.api_call", side_effect=bot.TelegramApiError("bad token")):
            bot.setup_bot()


class BotAdminTest(BotTestCase):
    ADMIN_ID = 555000

    def bind_admin(self):
        database.set_setting("telegram_admin_id", str(self.ADMIN_ID))

    def test_admin_denied_for_regular_user(self):
        self.handle(self.message("/admin"))
        self.assertIn("только администратору", self.sent[-1]["text"])
        self.handle(self.callback("a"))
        self.assertIn("только администратору", self.sent[-1]["text"])

    def test_admin_home_lists_and_logs(self):
        self.bind_admin()
        order = self.make_sell_order()
        self.handle(self.message("/admin", user_id=self.ADMIN_ID))
        text = self.sent[-1]["text"]
        self.assertIn("Админка SilentSink Swap", text)
        self.assertIn("Требуют внимания", text)
        callbacks = [btn.get("callback_data") for row in self.sent[-1]["markup"]["inline_keyboard"] for btn in row]
        self.assertIn("al:attention:0", callbacks)
        self.assertIn("lg", callbacks)

        self.handle(self.callback("al:attention:0", user_id=self.ADMIN_ID))
        self.assertIn(order["order_number"], self.sent[-1]["text"])

        self.handle(self.callback(f"ao:{order['id']}", user_id=self.ADMIN_ID))
        self.assertIn("Сделка " + order["order_number"], self.sent[-1]["text"])
        self.assertIn("Назначить адрес", str(self.sent[-1]["markup"]))

        self.handle(self.message("/logs", user_id=self.ADMIN_ID))
        self.assertIn("Логи системы", self.sent[-1]["text"])
        self.assertIn(order["order_number"], self.sent[-1]["text"])

    def test_admin_manages_sell_deal_from_bot(self):
        self.bind_admin()
        order = self.make_sell_order()
        self.handle(self.callback(f"aa:{order['id']}", user_id=self.ADMIN_ID))
        self.assertIn("Пришлите адрес", self.sent[-1]["text"])
        self.handle(self.message(USDT_TRC20_WALLET, user_id=self.ADMIN_ID))
        self.assertEqual(orders.get_order(order["id"])["status"], "awaiting_tx")
        self.assertEqual(orders.get_order(order["id"])["deposit_address"], USDT_TRC20_WALLET)

        orders.submit_tx(order["public_token"], "a" * 64)
        self.handle(self.callback(f"ac:{order['id']}", user_id=self.ADMIN_ID))
        self.assertEqual(orders.get_order(order["id"])["status"], "processing")

        self.handle(self.callback(f"af:{order['id']}", user_id=self.ADMIN_ID))
        self.assertIn("референс", self.sent[-1]["text"].lower())
        self.handle(self.message("PAY-778899", user_id=self.ADMIN_ID))
        done = orders.get_order(order["id"])
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["payout_reference"], "PAY-778899")

    def test_admin_search_and_reject(self):
        self.bind_admin()
        order = self.make_sell_order()
        self.handle(self.callback("as", user_id=self.ADMIN_ID))
        self.handle(self.message(order["order_number"], user_id=self.ADMIN_ID))
        self.assertIn(order["order_number"], self.sent[-1]["text"])

        self.handle(self.callback(f"aj:{order['id']}", user_id=self.ADMIN_ID))
        self.handle(self.message("Нет подтверждения источника", user_id=self.ADMIN_ID))
        self.assertEqual(orders.get_order(order["id"])["status"], "rejected")

    def test_new_order_notification_has_admin_buttons(self):
        self.bind_admin()
        order = self.make_sell_order()
        with database.db_session() as conn:
            row = conn.execute(
                "SELECT reply_markup FROM notifications WHERE chat_id = ? ORDER BY id DESC",
                (str(self.ADMIN_ID),),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertIn("Открыть заявку в админке", row["reply_markup"])
        self.assertIn(f"aa:{order['id']}", row["reply_markup"])


class OutboxIntegrationTest(BotTestCase):
    def test_notifications_delivered_by_worker_sender(self):
        self.handle(self.message("/start admin_" + database.get_admin_link_code(),
                                 user_id=555000, chat_id=555000))
        order = self.make_sell_order()
        delivered = []

        def fake_sender(chat_id, text, markup=None):
            delivered.append((chat_id, text, markup))
            return {"message_id": 1}

        sent, failed = notifications.process_pending_notifications(fake_sender)
        self.assertEqual((sent, failed), (1, 0))
        self.assertEqual(delivered[0][0], "555000")
        self.assertIn(order["order_number"], delivered[0][1])
        markup = delivered[0][2] or {}
        callbacks = [btn.get("callback_data") for row in markup.get("inline_keyboard", []) for btn in row]
        self.assertTrue(any(str(item).startswith("ao:") for item in callbacks))
        self.assertTrue(any(str(item).startswith("aa:") for item in callbacks))

    def test_admin_feed_written_without_telegram(self):
        order = self.make_sell_order()
        feed = (self.tmp / "admin_feed.jsonl").read_text(encoding="utf-8")
        self.assertIn("Новая заявка", feed)
        self.assertIn(order["order_number"], feed)


if __name__ == "__main__":
    unittest.main()
