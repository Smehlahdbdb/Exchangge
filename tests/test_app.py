# -*- coding: utf-8 -*-
"""Интеграционные тесты сайта, API, админки и Telegram Mini App."""

import io
import json
import re
import shutil
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

import app as app_module
import config
import database
import geo
import notifications
import orders
import rates
import runtime_settings
import security
try:
    from .helpers import (
        BTC_WALLET, ETH_WALLET, LTC_WALLET, SOL_WALLET, USDT_TON_WALLET, USDT_TRC20_WALLET,
        XMR_WALLET, ZEC_WALLET, admin_login, csrf_from_html,
        fixture_snapshot, sign_init_data,
    )
except ImportError:
    from helpers import (
        BTC_WALLET, ETH_WALLET, LTC_WALLET, SOL_WALLET, USDT_TON_WALLET, USDT_TRC20_WALLET,
        XMR_WALLET, ZEC_WALLET, admin_login, csrf_from_html,
        fixture_snapshot, sign_init_data,
    )

ADMIN_CHAT = "999000111"
BOT_TOKEN = "123456:TEST-BOT-TOKEN"
TG_USER = {"id": 777001, "first_name": "Иван", "username": "ivan_test", "language_code": "ru"}
TG_OTHER = {"id": 777002, "first_name": "Другой", "username": "other_user", "language_code": "ru"}
TRON_TX = "a1" * 32
TRON_TX_2 = "c3" * 32
ETH_TX = "0x" + "b2" * 32
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 120


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="shadow-app-"))
        self.snapshot = fixture_snapshot()
        self.app = app_module.create_app({
            "TESTING": True,
            "INSTANCE_DIR": str(self.tmp),
            "SECRET_KEY": "test-secret-key",
            "ADMIN_LOGIN": "admin",
            "ADMIN_PASSWORD": "test-admin-pass",
            "RATE_SERVICE": rates.StaticRateService(self.snapshot),
            "BOT_TOKEN": BOT_TOKEN,
            "BOT_USERNAME": "shadow_test_bot",
            "APP_BASE_URL": "",
            "WEBAPP_URL": "",
        })
        self.client = self.app.test_client()
        self.csrf = ""
        security.reset_login_failures("127.0.0.1")

    def tearDown(self):
        security.reset_login_failures("127.0.0.1")
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- помощники ---------------------------------------------------------
    def refresh_csrf(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.csrf = csrf_from_html(resp.get_data(as_text=True))
        return self.csrf

    def post_json(self, url, payload, csrf=True, headers=None, expect=None):
        hdrs = dict(headers or {})
        if csrf:
            hdrs["X-CSRF-Token"] = self.csrf
        resp = self.client.post(url, json=payload, headers=hdrs)
        if expect is not None:
            self.assertEqual(resp.status_code, expect, resp.get_data(as_text=True)[:500])
        return resp

    def post_form(self, url, data, csrf_token=None, headers=None, expect=None):
        hdrs = dict(headers or {})
        payload = dict(data)
        if csrf_token is not False:
            payload.setdefault("csrf_token", csrf_token or self.csrf)
        resp = self.client.post(url, data=payload, headers=hdrs)
        if expect is not None:
            self.assertEqual(resp.status_code, expect, resp.get_data(as_text=True)[:500])
        return resp

    def login_admin(self):
        resp = admin_login(self.client, "admin", "test-admin-pass")
        self.assertEqual(resp.status_code, 302, resp.get_data(as_text=True)[:300])
        page = self.client.get("/admin")
        self.assertEqual(page.status_code, 200)
        self.csrf = csrf_from_html(page.get_data(as_text=True))
        return self.csrf

    def sell_payload(self, **overrides):
        data = {
            "direction": "sell", "asset": "USDT", "fiat": "RUB", "network": "TRC20",
            "amount": "100", "accept_terms": "1", "accept_rules": "1",
            "customer_name": "Иван Тестов", "contact_telegram": "@ivan_test",
            "bank_name": "Сбербанк", "payout_recipient": "Иван Тестов",
            "payout_details": "2202 2000 0000 0001",
        }
        data.update(overrides)
        return data

    def buy_payload(self, **overrides):
        data = {
            "direction": "buy", "asset": "USDT", "fiat": "RUB", "network": "TRC20",
            "amount": "7920", "accept_terms": "1", "accept_rules": "1",
            "customer_name": "Пётр Покупатель", "contact_email": "petr@example.com",
            "payout_wallet": USDT_TRC20_WALLET, "payer_bank": "Т-Банк",
            "payer_name": "Пётр Покупатель",
        }
        data.update(overrides)
        return data

    def create_order(self, payload, headers=None, expect=201):
        resp = self.post_json("/api/orders", payload, headers=headers, expect=expect)
        data = resp.get_json()
        return data

    def order_row(self, token):
        return orders.get_order_by_token(token)

    def notifications_for(self, chat_id):
        with database.db_session() as conn:
            rows = conn.execute(
                "SELECT * FROM notifications WHERE chat_id = ? ORDER BY id", (str(chat_id),)
            ).fetchall()
        return [dict(r) for r in rows]

    def feed_text(self):
        path = self.tmp / "admin_feed.jsonl"
        return path.read_text(encoding="utf-8") if path.exists() else ""


class PublicPagesTest(AppTestCase):
    def test_pages_render(self):
        resp = self.client.get("/")
        self.assertEqual(self.client.get("/mini").status_code, 200)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("SilentSink Swap", html)
        self.assertIn("курс на экране", html.lower())
        self.assertIn("Обмен фиата и криптовалюты", html)
        self.assertIn("ticker", html)
        self.assertIn("KZT", html)
        self.assertIn("BYN", html)
        self.assertIn("GEL", html)
        self.assertIn("MDL", html)
        self.assertIn("Продать криптовалюту", html)
        self.assertIn("Купить криптовалюту", html)
        self.assertIn("Крипто-обмен", html)
        self.assertIn('name="fiat" value="RUB"', html)
        self.assertIn("Список валют", html)
        self.assertIn("Живой курс", html)
        self.assertIn("15 мин", html)
        self.assertIn("Обменять", html)
        self.assertNotIn("Контакт, если нужен ответ", html)
        self.assertNotIn("Куда выплатить фиат", html)
        self.assertNotIn("Банк оплаты", html)
        self.assertNotIn("ФИО плательщика", html)
        self.assertIn('name="csrf-token"', html)
        self.assertIn("tg-tabbar", html)
        self.assertIn("telegram-web-app.js", html)
        self.assertIn("USDT", html)
        self.assertNotIn("Google Finance", html)
        self.assertNotIn("google_rate", html)
        self.assertNotIn("12%", html)
        self.assertNotIn("KYC", html)
        self.assertNotIn("миксер", html.lower())

        for path in ("/order/new?direction=sell&asset=USDT&fiat=RUB&amount=100",
                     "/order/new?direction=buy&asset=BTC&fiat=KZT&amount=50000",
                     "/orders", "/terms", "/rules", "/aml"):
            with self.subTest(path=path):
                r = self.client.get(path)
                self.assertEqual(r.status_code, 200, path)
                self.assertIn("SilentSink Swap", r.get_data(as_text=True))

    def test_default_tab_is_crypto_swap(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('"direction": "swap"', html)
        self.assertIn('"asset": "USDT"', html)
        self.assertIn('"receive_asset": "BTC"', html)
        self.assertIn('class="dir-tab is-active" data-direction-btn="swap"', html)
        self.assertNotIn('class="dir-tab is-active" data-direction-btn="sell"', html)

        mini = self.client.get("/mini").get_data(as_text=True)
        self.assertIn('"direction": "swap"', mini)
        self.assertIn('class="dir-tab is-active" data-direction-btn="swap"', mini)

        # Явный direction сохраняется (сайт, старые ссылки).
        explicit = self.client.get("/?direction=sell").get_data(as_text=True)
        self.assertIn('"direction": "sell"', explicit)
        self.assertIn('class="dir-tab is-active" data-direction-btn="sell"', explicit)

        # /order/new без direction — по-прежнему шаг реквизитов (продажа).
        step2 = self.client.get("/order/new?asset=USDT&fiat=RUB&amount=100")
        self.assertEqual(step2.status_code, 200)
        self.assertIn('"direction": "sell"', step2.get_data(as_text=True))

    def test_order_new_prefill_and_invalid_params(self):
        r = self.client.get("/order/new?direction=buy&asset=BTC&fiat=KZT&network=Bitcoin&amount=50000")
        html = r.get_data(as_text=True)
        self.assertIn("Bitcoin", html)
        self.assertIn("KZT", html)
        self.assertIn("Контакт, если нужен ответ", html)
        self.assertIn("Адрес вашего кошелька", html)
        # Без валюты реквизиты не открываем — возвращаем на обмен.
        r = self.client.get("/order/new?direction=hack&asset=DOGE&fiat=USD&network=bad&amount=abc")
        self.assertEqual(r.status_code, 302)

    def test_healthz_and_rates_api(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["app"], "SilentSink Swap")
        self.assertTrue(data["rates_updated_at"])

        r = self.client.get("/api/rates")
        self.assertEqual(r.status_code, 200)
        payload = r.get_json()
        self.assertTrue(payload["ok"])
        payload = payload["rates"]
        self.assertEqual(payload["source"]["label"], "Google Finance")
        self.assertEqual(payload["fee_percent"], "5")
        self.assertEqual(payload["pairs"]["USDT"]["RUB"]["sell_rate"], "85.5")
        self.assertEqual(payload["pairs"]["USDT"]["RUB"]["buy_rate"], "94.736842")
        self.assertEqual(payload["fiats"]["RUB"]["per_usd"], "90")
        self.assertEqual(payload["fiats"]["RUB"]["symbol"], "₽")
        self.assertEqual(payload["crypto"]["USDT"]["symbol"], "₮")
        self.assertEqual(payload["crypto"]["BTC"]["symbol"], "₿")
        self.assertIn("age_seconds", payload)
        self.assertIn("diagnostics", payload)
        self.assertEqual(payload["limits"], {"min_usd": "20", "max_usd": "50000"})

    def test_404_pages_and_api(self):
        r = self.client.get("/order/does-not-exist")
        self.assertEqual(r.status_code, 404)
        self.assertIn("Страница не найдена", r.get_data(as_text=True))
        r = self.client.get("/api/orders/does-not-exist")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.get_json()["error"]["code"], "not_found")
        r = self.client.get("/order/does-not-exist/receipt")
        self.assertEqual(r.status_code, 404)


class QuoteApiTest(AppTestCase):
    def test_quote_get_sell_and_buy(self):
        self.refresh_csrf()
        r = self.client.get("/api/quote?direction=sell&asset=USDT&fiat=RUB&amount=100")
        self.assertEqual(r.status_code, 200)
        q = r.get_json()["quote"]
        self.assertEqual(q["customer_rate"], "85.5")
        self.assertEqual(q["amount_receive"], "8550")
        self.assertEqual(q["fee_value_fiat"], "450")
        self.assertEqual(q["google_rate"], "90")

        r = self.client.get("/api/quote?direction=buy&asset=USDT&fiat=RUB&amount=10000")
        self.assertEqual(r.status_code, 200)
        q = r.get_json()["quote"]
        self.assertEqual(q["send_code"], "RUB")
        self.assertEqual(q["receive_code"], "USDT")
        self.assertEqual(q["customer_rate"], "94.736842")
        self.assertEqual(q["amount_receive"], "105.555555")
        self.assertEqual(q["usd_volume"], "111.11")

        r = self.client.get("/api/quote?direction=swap&asset=USDT&receive_asset=BTC&amount=40000")
        self.assertEqual(r.status_code, 200)
        q = r.get_json()["quote"]
        self.assertEqual(q["amount_receive"], "0.95")

    def test_quote_post_requires_csrf(self):
        r = self.client.post("/api/quote", data={"direction": "sell", "asset": "USDT", "fiat": "RUB", "amount": "100"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["error"]["code"], "bad_request")
        self.assertIn("CSRF", r.get_json()["error"]["message"])

    def test_quote_post_and_errors(self):
        self.refresh_csrf()
        r = self.post_json("/api/quote", {"direction": "sell", "asset": "USDT", "fiat": "RUB", "amount": "50"}, expect=200)
        self.assertEqual(r.get_json()["quote"]["amount_receive"], "4275")

        r = self.post_json("/api/quote", {"direction": "sell", "asset": "USDT", "fiat": "RUB", "amount": "5"}, expect=422)
        err = r.get_json()["error"]
        self.assertEqual(err["code"], "amount_below_min")
        self.assertEqual(err["field"], "amount")
        self.assertIn("Минимальная сумма", err["message"])

        r = self.post_json("/api/quote", {"direction": "buy", "asset": "BTC", "fiat": "RUB", "amount": "999999999"}, expect=422)
        self.assertEqual(r.get_json()["error"]["code"], "amount_above_max")

        r = self.post_json("/api/quote", {"direction": "sell", "asset": "USDT", "fiat": "RUB", "amount": ""}, expect=422)
        self.assertEqual(r.get_json()["error"]["code"], "amount_required")


class SellFlowTest(AppTestCase):
    def test_sell_full_cycle(self):
        self.refresh_csrf()
        database.set_setting("telegram_admin_id", ADMIN_CHAT)

        data = self.create_order(self.sell_payload())
        self.assertTrue(data["ok"])
        token = data["token"]
        order = data["order"]
        self.assertRegex(order["order_number"], r"^SS-[0-9A-F]{6}$")
        self.assertEqual(order["status"], "awaiting_address")
        self.assertEqual(order["amount_send"], "100")
        self.assertEqual(order["amount_receive"], "8550")
        self.assertEqual(order["google_rate"], "90")
        self.assertEqual(order["customer_rate"], "85.5")
        self.assertEqual(order["fee_percent"], "5")
        self.assertEqual(order["fee_percent_label"], "5")
        self.assertEqual(order["deposit_address"], "")
        self.assertFalse(order["is_expired"])
        self.assertFalse(order["telegram_linked"])
        self.assertEqual(order["contact_telegram"], "ivan_test")
        self.assertEqual(order["public_token"], token)

        row = self.order_row(token)
        oid = row["id"]

        # Уведомление админу о новой заявке: outbox + резервная лента.
        admin_msgs = self.notifications_for(ADMIN_CHAT)
        self.assertEqual(len(admin_msgs), 1)
        self.assertEqual(admin_msgs[0]["status"], "pending")
        self.assertIn(order["order_number"], admin_msgs[0]["text"])
        self.assertIn("Нужно назначить адрес", admin_msgs[0]["text"])
        self.assertIn("Сбербанк", admin_msgs[0]["text"])
        self.assertIn("2202 2000 0000 0001", admin_msgs[0]["text"])
        self.assertIn(order["order_number"], self.feed_text())
        self.assertIn("Открыть заявку в админке", admin_msgs[0]["reply_markup"])

        # Публичная страница заявки и API.
        r = self.client.get(f"/order/{token}")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn(order["order_number"], html)
        self.assertIn('t.me/shadow_test_bot?start=ord_', html)
        r = self.client.get(f"/api/orders/{token}")
        self.assertEqual(r.get_json()["order"]["status"], "awaiting_address")
        self.assertTrue(r.get_json()["order"]["events"])

        # До назначения адреса хэш отправить нельзя.
        r = self.post_json(f"/api/orders/{token}/tx", {"tx_hash": TRON_TX}, expect=409)
        self.assertEqual(r.get_json()["error"]["code"], "address_not_set")

        # Админ входит и назначает адрес.
        self.login_admin()
        r = self.client.get("/admin")
        self.assertEqual(r.status_code, 200)
        self.assertIn(order["order_number"], self.client.get("/admin/orders").get_data(as_text=True))
        self.assertIn("Сбербанк", self.client.get(f"/admin/orders/{oid}").get_data(as_text=True))

        r = self.post_form(f"/admin/orders/{oid}/address", {"deposit_address": "плохой-адрес"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.order_row(token)["status"], "awaiting_address")
        r = self.client.get(f"/admin/orders/{oid}")
        self.assertIn("Некорректный адрес", r.get_data(as_text=True))

        r = self.post_form(f"/admin/orders/{oid}/address", {"deposit_address": USDT_TRC20_WALLET, "note": "Ждём перевод"})
        self.assertEqual(r.status_code, 302)
        row = self.order_row(token)
        self.assertEqual(row["status"], "awaiting_tx")
        self.assertEqual(row["deposit_address"], USDT_TRC20_WALLET)
        self.assertEqual(row["client_note"], "Ждём перевод")
        # Первый назначенный адрес стал адресом по умолчанию.
        self.assertEqual(orders.get_default_wallet("USDT", "TRC20"), USDT_TRC20_WALLET)
        r = self.client.get(f"/order/{token}")
        self.assertIn(USDT_TRC20_WALLET, r.get_data(as_text=True))

        # Новая заявка на ту же пару сразу получает адрес по умолчанию и статус awaiting_tx.
        second = self.create_order(self.sell_payload(amount="25"))["order"]
        self.assertEqual(second["status"], "awaiting_tx")
        self.assertEqual(second["deposit_address"], USDT_TRC20_WALLET)
        # Публичный (form-data) запрос тоже работает.
        form_resp = self.post_form("/api/orders", self.sell_payload(amount="30"), expect=201)
        self.assertEqual(form_resp.get_json()["order"]["status"], "awaiting_tx")

        # Клиент отправляет хэш: неверный формат отклоняется.
        r = self.post_json(f"/api/orders/{token}/tx", {"tx_hash": "0x123"}, expect=422)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_tx_hash")
        self.assertEqual(r.get_json()["error"]["field"], "tx_hash")
        self.assertEqual(self.order_row(token)["status"], "awaiting_tx")

        r = self.post_json(f"/api/orders/{token}/tx", {"tx_hash": TRON_TX}, expect=200)
        o = r.get_json()["order"]
        self.assertEqual(o["status"], "under_review")
        self.assertEqual(o["tx_hash"], TRON_TX)
        self.assertTrue(o["tx_submitted_at"])
        self.assertIn(f"tronscan.org/#/transaction/{TRON_TX}", o["tx_url"])

        admin_msgs = self.notifications_for(ADMIN_CHAT)
        self.assertEqual(len(admin_msgs), 4)  # 3 заявки + хэш
        self.assertIn("хэш транзакции", admin_msgs[-1]["text"])
        self.assertIn(TRON_TX, admin_msgs[-1]["text"])

        # После отправки хэша курс не обновить и заявку не отменить.
        r = self.post_json(f"/api/orders/{token}/refresh-quote", {}, expect=409)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_status")
        r = self.post_json(f"/api/orders/{token}/cancel", {}, expect=409)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_status")
        # Повторный хэш тоже нельзя.
        r = self.post_json(f"/api/orders/{token}/tx", {"tx_hash": TRON_TX}, expect=409)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_status")

        # Админ подтверждает поступление.
        r = self.post_form(f"/admin/orders/{oid}/action", {"action": "confirm_receipt", "note": "Вижу перевод"})
        self.assertEqual(r.status_code, 302)
        row = self.order_row(token)
        self.assertEqual(row["status"], "processing")
        self.assertEqual(row["client_note"], "Вижу перевод")
        # Завершить из processing без референса нельзя.
        r = self.post_form(f"/admin/orders/{oid}/action", {"action": "complete"})
        self.assertEqual(self.order_row(token)["status"], "processing")
        self.assertIn("референс", self.client.get(f"/admin/orders/{oid}").get_data(as_text=True).lower())
        # Неизвестное действие.
        self.post_form(f"/admin/orders/{oid}/action", {"action": "explode"})
        self.assertEqual(self.order_row(token)["status"], "processing")
        # Внутренняя заметка.
        self.post_form(f"/admin/orders/{oid}/note", {"admin_comment": "Проверено вручную"})
        self.assertEqual(self.order_row(token)["admin_comment"], "Проверено вручную")
        self.assertNotIn("Проверено вручную", json.dumps(self.client.get(f"/api/orders/{token}").get_json(), ensure_ascii=False))

        # Завершение с референсом выплаты.
        r = self.post_form(f"/admin/orders/{oid}/action", {"action": "complete", "payout_reference": "PAY-778899"})
        self.assertEqual(r.status_code, 302)
        row = self.order_row(token)
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["payout_reference"], "PAY-778899")
        self.assertTrue(row["completed_at"])
        self.assertEqual(self.client.get(f"/api/orders/{token}").get_json()["order"]["status"], "completed")

        # Повторные действия по завершённой заявке отклоняются.
        self.post_form(f"/admin/orders/{oid}/action", {"action": "reject", "note": "Поздно"})
        self.assertEqual(self.order_row(token)["status"], "completed")
        self.post_form(f"/admin/orders/{oid}/action", {"action": "cancel"})
        self.assertEqual(self.order_row(token)["status"], "completed")
        # Адрес после отправки хэша менять нельзя.
        self.post_form(f"/admin/orders/{oid}/address", {"deposit_address": USDT_TRC20_WALLET})
        self.assertEqual(self.order_row(token)["deposit_address"], USDT_TRC20_WALLET)

        # Статистика и фильтры админки.
        stats = orders.admin_stats()
        self.assertEqual(stats["completed"], 1)
        self.assertEqual(stats["total"], 3)
        self.assertGreater(stats["completed_usd"], 0)
        self.assertIn(order["order_number"], self.client.get("/admin/orders?group=completed").get_data(as_text=True))
        self.assertIn(order["order_number"], self.client.get("/admin/orders?q=" + order["order_number"]).get_data(as_text=True))
        self.assertNotIn(second["order_number"], self.client.get("/admin/orders?group=completed").get_data(as_text=True))
        r = self.client.get("/admin/orders?q=%25")
        self.assertEqual(r.status_code, 200)

    def test_reject_and_topup_link_notifications(self):
        self.refresh_csrf()
        database.set_setting("telegram_admin_id", ADMIN_CHAT)
        token = self.create_order(self.sell_payload())["token"]
        oid = self.order_row(token)["id"]
        # Привязка к Telegram до действий админа.
        orders.link_order_to_telegram(token, TG_USER["id"])
        self.login_admin()
        # Отклонить без причины нельзя.
        self.post_form(f"/admin/orders/{oid}/action", {"action": "reject", "note": ""})
        self.assertEqual(self.order_row(token)["status"], "awaiting_address")
        self.post_form(f"/admin/orders/{oid}/action", {"action": "reject", "note": "Не удалось проверить источник"})
        row = self.order_row(token)
        self.assertEqual(row["status"], "rejected")
        self.assertEqual(row["reject_reason"], "Не удалось проверить источник")
        # Отменять отклонённую заявку нельзя.
        self.post_form(f"/admin/orders/{oid}/action", {"action": "cancel"})
        self.assertEqual(self.order_row(token)["status"], "rejected")

        msgs = self.notifications_for(TG_USER["id"])
        self.assertEqual(len(msgs), 1)
        self.assertIn("Заявка отклонена", msgs[0]["text"])
        self.assertIn("Не удалось проверить источник", msgs[0]["text"])
        self.assertIn(f"/order/{token}", msgs[0]["text"])
        self.assertIn("Открыть заявку", msgs[0]["reply_markup"])

        # Админ может отменить заявку до отправки клиентом средств.
        token2 = self.create_order(self.sell_payload(contact_email="a@b.ru", contact_telegram=""))["token"]
        oid2 = self.order_row(token2)["id"]
        self.post_form(f"/admin/orders/{oid2}/action", {"action": "cancel", "note": "Клиент передумал"})
        self.assertEqual(self.order_row(token2)["status"], "cancelled")
        # Отменить заявку в under_review нельзя — только отклонить.
        token3 = self.create_order(self.sell_payload())["token"]
        row3 = self.order_row(token3)
        orders.set_default_wallet("USDT", "TRC20", USDT_TRC20_WALLET)
        self.post_form(
            f"/admin/orders/{row3['id']}/address",
            {"deposit_address": USDT_TRC20_WALLET},
        )
        self.post_json(f"/api/orders/{token3}/tx", {"tx_hash": TRON_TX}, expect=200)
        self.post_form(f"/admin/orders/{row3['id']}/action", {"action": "cancel"})
        self.assertEqual(self.order_row(token3)["status"], "under_review")

    def test_reject_only_from_active(self):
        self.refresh_csrf()
        token = self.create_order(self.sell_payload())["token"]
        self.login_admin()
        oid = self.order_row(token)["id"]
        self.post_form(f"/admin/orders/{oid}/action", {"action": "cancel"})
        self.assertEqual(self.order_row(token)["status"], "cancelled")
        self.post_form(f"/admin/orders/{oid}/action", {"action": "reject", "note": "поздно"})
        self.assertEqual(self.order_row(token)["status"], "cancelled")


class QuoteExpiryTest(AppTestCase):
    def expire(self, order_id, seconds_ago=60):
        past = database.iso(database.now_utc().replace(microsecond=0) - __import__("datetime").timedelta(seconds=seconds_ago))
        with database.db_session() as conn:
            conn.execute("UPDATE orders SET quote_expires_at = ? WHERE id = ?", (past, order_id))

    def test_expired_quote_blocks_tx_and_refresh_fixes_it(self):
        self.refresh_csrf()
        orders.set_default_wallet("USDT", "TRC20", USDT_TRC20_WALLET)
        token = self.create_order(self.sell_payload())["token"]
        oid = self.order_row(token)["id"]
        self.expire(oid)

        o = self.client.get(f"/api/orders/{token}").get_json()["order"]
        self.assertTrue(o["is_expired"])
        self.assertIn("истёк", o["status_message"].lower())
        r = self.post_json(f"/api/orders/{token}/tx", {"tx_hash": TRON_TX}, expect=409)
        self.assertEqual(r.get_json()["error"]["code"], "quote_expired")
        self.assertEqual(self.order_row(token)["status"], "awaiting_tx")

        r = self.post_json(f"/api/orders/{token}/refresh-quote", {}, expect=200)
        o = r.get_json()["order"]
        self.assertFalse(o["is_expired"])
        self.assertEqual(o["status"], "awaiting_tx")
        self.assertEqual(o["amount_receive"], "8550")
        # Срок снова в будущем.
        self.assertGreater(o["quote_expires_at"], database.iso())

        # Теперь хэш принимается.
        r = self.post_json(f"/api/orders/{token}/tx", {"tx_hash": TRON_TX}, expect=200)
        self.assertEqual(r.get_json()["order"]["status"], "under_review")

    def test_client_cancel_and_refresh_blocked_after_cancel(self):
        self.refresh_csrf()
        orders.set_default_wallet("USDT", "TRC20", USDT_TRC20_WALLET)
        database.set_setting("telegram_admin_id", ADMIN_CHAT)
        token = self.create_order(self.sell_payload())["token"]
        r = self.post_json(f"/api/orders/{token}/cancel", {}, expect=200)
        self.assertEqual(r.get_json()["order"]["status"], "cancelled")
        self.assertEqual(self.order_row(token)["client_note"], "Заявка отменена клиентом до отправки средств.")
        msgs = self.notifications_for(ADMIN_CHAT)
        self.assertTrue(any("отменил заявку" in m["text"] for m in msgs))

        r = self.post_json(f"/api/orders/{token}/refresh-quote", {}, expect=409)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_status")
        r = self.post_json(f"/api/orders/{token}/cancel", {}, expect=409)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_status")
        r = self.post_json(f"/api/orders/{token}/tx", {"tx_hash": TRON_TX}, expect=409)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_status")

    def test_refresh_allowed_in_awaiting_address(self):
        self.refresh_csrf()
        token = self.create_order(self.sell_payload())["token"]
        r = self.post_json(f"/api/orders/{token}/refresh-quote", {}, expect=200)
        self.assertEqual(r.get_json()["order"]["status"], "awaiting_address")
        self.assertFalse(r.get_json()["order"]["is_expired"])


class CreateValidationTest(AppTestCase):
    def test_validation_errors(self):
        self.refresh_csrf()
        cases = [
            (self.sell_payload(accept_rules=""), "terms_required", "accept_rules", 422),
            (self.sell_payload(accept_terms="no"), "terms_required", "accept_terms", 422),
            (self.sell_payload(direction="hold"), "invalid_direction", "direction", 422),
            (self.sell_payload(asset="DOGE"), "invalid_asset", "asset", 422),
            (self.sell_payload(fiat="USD"), "invalid_fiat", "fiat", 422),
            (self.sell_payload(network="Bitcoin"), "invalid_network", "network", 422),
            (self.sell_payload(network="Bitcoin"), "invalid_network", "network", 422),
            (self.sell_payload(customer_name="A"), "invalid_name", "customer_name", 422),
            (self.sell_payload(contact_telegram="x"), "invalid_telegram", "contact_telegram", 422),
            (self.sell_payload(contact_telegram="", contact_email="not-an-email"), "invalid_email", "contact_email", 422),
            (self.sell_payload(bank_name="Неизвестный банк"), "invalid_bank", "bank_name", 422),
            (self.sell_payload(payout_recipient="И"), "invalid_recipient", "payout_recipient", 422),
            (self.sell_payload(payout_details="abcdef"), "invalid_details", "payout_details", 422),
            (self.sell_payload(payout_details="12"), "invalid_details", "payout_details", 422),
            (self.sell_payload(amount="10"), "amount_below_min", "amount", 422),
            (self.sell_payload(amount="60000"), "amount_above_max", "amount", 422),
            (self.sell_payload(amount="abc"), "invalid_amount", "amount", 422),
            (self.buy_payload(payout_wallet="0x123"), "invalid_wallet", "payout_wallet", 422),
            (self.buy_payload(amount="100"), "amount_below_min", "amount", 422),
            (self.buy_payload(network="Bitcoin"), "invalid_network", "network", 422),
        ]
        for payload, code, field, status in cases:
            with self.subTest(code=code, field=field, payload={k: payload.get(k) for k in ("direction", "amount", "network")}):
                r = self.post_json("/api/orders", payload)
                self.assertEqual(r.status_code, status, r.get_data(as_text=True)[:300])
                body = r.get_json()
                self.assertFalse(body["ok"])
                self.assertEqual(body["error"]["code"], code, body)
                self.assertEqual(body["error"]["field"], field, body)
        # Ни одна невалидная заявка не создалась.
        self.assertEqual(orders.admin_stats()["total"], 0)

    def test_optional_name_and_contact(self):
        self.refresh_csrf()
        payload = self.sell_payload(customer_name="", contact_telegram="", contact_email="")
        r = self.post_json("/api/orders", payload, expect=201)
        order = r.get_json()["order"]
        self.assertEqual(order["customer_name"], "Клиент")
        self.assertEqual(order["contact_telegram"], "")
        self.assertEqual(order["contact_email"], "")

    def test_buy_without_payer_details(self):
        self.refresh_csrf()
        payload = self.buy_payload(payer_bank="", payer_name="")
        r = self.post_json("/api/orders", payload, expect=201)
        order = r.get_json()["order"]
        self.assertEqual(order["payer_bank"], "")
        self.assertEqual(order["payer_name"], "")
        self.assertEqual(order["payout_wallet"], payload["payout_wallet"])

    def test_csrf_required_for_create(self):
        r = self.client.post("/api/orders", json=self.sell_payload())
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["error"]["code"], "bad_request")
        self.assertEqual(orders.admin_stats()["total"], 0)

    def test_form_data_and_alt_banks(self):
        self.refresh_csrf()
        payload = self.sell_payload(asset="BTC", network="Bitcoin", fiat="KZT", amount="0.001",
                                    bank_name="Kaspi Bank", contact_telegram="", contact_email="User@Example.COM")
        r = self.post_form("/api/orders", payload, expect=201)
        o = r.get_json()["order"]
        self.assertEqual(o["status"], "awaiting_address")
        self.assertEqual(o["asset"], "BTC")
        self.assertEqual(o["fiat"], "KZT")
        self.assertEqual(o["amount_send"], "0.001")
        self.assertEqual(o["amount_receive"], "17100")  # 0.001 BTC × (40000 × 450 × 0,95)
        self.assertEqual(o["contact_email"], "user@example.com")
        self.assertEqual(o["contact_telegram"], "")


class BuyFlowTest(AppTestCase):
    def proof_data(self, **overrides):
        data = {
            "proof_payer_name": "Пётр Покупатель",
            "proof_payer_bank": "Т-Банк",
            "proof_reference": "OP-778899",
            "proof_note": "Оплата по реквизитам",
        }
        data.update(overrides)
        return data

    def post_proof(self, token, data=None, receipt=PNG_BYTES, filename="receipt.png", csrf=True):
        form = dict(data if data is not None else self.proof_data())
        if receipt is not None:
            form["receipt"] = (io.BytesIO(receipt), filename)
        headers = {"X-CSRF-Token": self.csrf} if csrf else {}
        return self.client.post(
            f"/api/orders/{token}/proof", data=form, headers=headers,
            content_type="multipart/form-data",
        )

    def test_buy_full_cycle(self):
        self.refresh_csrf()
        database.set_setting("telegram_admin_id", ADMIN_CHAT)
        data = self.create_order(self.buy_payload())
        token = data["token"]
        order = data["order"]
        self.assertEqual(order["status"], "awaiting_requisites")
        self.assertEqual(order["amount_send"], "7920")
        self.assertEqual(order["amount_receive"], "83.6")
        self.assertEqual(order["send_code"], "RUB")
        self.assertEqual(order["receive_code"], "USDT")
        self.assertEqual(order["usd_volume"], "88")
        self.assertEqual(order["payment_amount"], "7920")
        self.assertEqual(order["payout_wallet"], USDT_TRC20_WALLET)
        self.assertEqual(order["payer_bank"], "Т-Банк")
        oid = self.order_row(token)["id"]

        # Привязываем к Telegram, чтобы проверить уведомления клиенту.
        orders.link_order_to_telegram(token, TG_USER["id"])

        # До выдачи реквизитов подтверждение оплаты невозможно.
        r = self.post_proof(token)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["error"]["code"], "requisites_not_ready")

        admin_msgs = self.notifications_for(ADMIN_CHAT)
        self.assertEqual(len(admin_msgs), 1)
        self.assertIn("Нужно выдать реквизиты", admin_msgs[0]["text"])

        # Админ выдаёт реквизиты.
        self.login_admin()
        r = self.post_form(f"/admin/orders/{oid}/requisites", {
            "payment_bank": "Сбербанк", "payment_recipient": "SilentSink Swap",
            "payment_details": "2202 2000 0000 1234", "payment_note": "Без комментария в платеже",
        })
        self.assertEqual(r.status_code, 302)
        row = self.order_row(token)
        self.assertEqual(row["status"], "awaiting_fiat_payment")
        self.assertEqual(row["payment_bank"], "Сбербанк")
        self.assertEqual(row["payment_recipient"], "SilentSink Swap")
        self.assertEqual(row["payment_details"], "2202 2000 0000 1234")
        self.assertEqual(row["payment_amount"], "7920")
        self.assertEqual(row["payment_note"], "Без комментария в платеже")

        client_msgs = self.notifications_for(TG_USER["id"])
        self.assertEqual(len(client_msgs), 1)
        self.assertIn("Реквизиты для оплаты готовы", client_msgs[0]["text"])
        self.assertIn("7\u00a0920 ₽", client_msgs[0]["text"])
        self.assertIn("2202 2000 0000 1234", client_msgs[0]["text"])

        # Ошибки реквизитов админа не меняют статус.
        r = self.post_form(f"/admin/orders/{oid}/requisites", {"payment_bank": "С", "payment_recipient": "", "payment_details": ""})
        self.assertEqual(self.order_row(token)["status"], "awaiting_fiat_payment")

        # Проверяем валидацию подтверждения оплаты.
        r = self.post_proof(token, receipt=None)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.get_json()["error"]["code"], "receipt_required")

        r = self.post_proof(token, receipt=b"not a receipt at all")
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_receipt")
        self.assertEqual(r.get_json()["error"]["field"], "receipt")

        r = self.post_proof(token, data=self.proof_data(proof_payer_bank="Неизвестный банк"))
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_bank")
        self.assertEqual(r.get_json()["error"]["field"], "proof_payer_bank")

        r = self.post_proof(token, data=self.proof_data(proof_payer_name="П"))
        self.assertEqual(r.get_json()["error"]["code"], "invalid_payer")
        r = self.post_proof(token, data=self.proof_data(proof_reference="12"))
        self.assertEqual(r.get_json()["error"]["code"], "invalid_reference")
        self.assertEqual(self.order_row(token)["status"], "awaiting_fiat_payment")
        # Ни один файл не сохранился после ошибок.
        uploads = list((self.tmp / "uploads" / "receipts").glob("*")) if (self.tmp / "uploads" / "receipts").exists() else []
        self.assertEqual(uploads, [])

        # Слишком большой чек отклоняется до сохранения.
        big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (5 * 1024 * 1024)
        r = self.post_proof(token, receipt=big)
        self.assertEqual(r.status_code, 413)
        self.assertEqual(r.get_json()["error"]["code"], "receipt_too_large")

        # Корректное подтверждение оплаты.
        r = self.post_proof(token)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True)[:500])
        o = r.get_json()["order"]
        self.assertEqual(o["status"], "under_review")
        self.assertTrue(o["has_proof_file"])
        self.assertEqual(o["proof_payer_name"], "Пётр Покупатель")
        self.assertEqual(o["proof_payer_bank"], "Т-Банк")
        self.assertEqual(o["proof_reference"], "OP-778899")
        self.assertTrue(o["proof_submitted_at"])
        row = self.order_row(token)
        self.assertTrue(row["proof_file"].startswith("receipts/"))
        stored = self.tmp / "uploads" / row["proof_file"]
        self.assertTrue(stored.exists())
        self.assertEqual(stored.read_bytes(), PNG_BYTES)

        # Чек доступен по публичной ссылке заявки и в админке.
        r = self.client.get(f"/order/{token}/receipt")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, PNG_BYTES)
        r = self.client.get(f"/admin/orders/{oid}/receipt")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, PNG_BYTES)

        # Админу ушло уведомление о подтверждении оплаты.
        admin_msgs = self.notifications_for(ADMIN_CHAT)
        self.assertIn("подтвердил оплату фиата", admin_msgs[-1]["text"])
        self.assertIn("OP-778899", admin_msgs[-1]["text"])

        # После подтверждения оплаты курс не обновить, повторно чек не отправить.
        r = self.post_json(f"/api/orders/{token}/refresh-quote", {}, expect=409)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_status")
        r = self.post_proof(token)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_status")
        r = self.post_json(f"/api/orders/{token}/cancel", {}, expect=409)

        # Админ подтверждает оплату и завершает заявку хэшем выплаты.
        self.post_form(f"/admin/orders/{oid}/action", {"action": "confirm_receipt"})
        self.assertEqual(self.order_row(token)["status"], "processing")
        r = self.post_form(f"/admin/orders/{oid}/action", {"action": "complete", "payout_tx_hash": "0x123"})
        self.assertEqual(self.order_row(token)["status"], "processing")
        self.assertIn("хэш", self.client.get(f"/admin/orders/{oid}").get_data(as_text=True).lower())
        self.post_form(f"/admin/orders/{oid}/action", {"action": "complete", "payout_tx_hash": TRON_TX_2})
        row = self.order_row(token)
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["payout_tx_hash"], TRON_TX_2)
        self.assertTrue(row["completed_at"])
        decorated = orders.decorate_order(row)
        self.assertEqual(decorated["payout_tx_url"], f"https://tronscan.org/#/transaction/{TRON_TX_2}")

        client_msgs = self.notifications_for(TG_USER["id"])
        texts = "\n".join(m["text"] for m in client_msgs)
        self.assertIn("Реквизиты для оплаты готовы", texts)
        self.assertIn("Средства подтверждены", texts)
        self.assertIn("Заявка завершена", texts)
        self.assertIn(TRON_TX_2, texts)

    def test_proof_formats_and_limits(self):
        self.refresh_csrf()
        token = self.create_order(self.buy_payload(network="ERC20", payout_wallet="0x" + "a" * 40))["token"]
        oid = self.order_row(token)["id"]
        self.login_admin()
        self.post_form(f"/admin/orders/{oid}/requisites", {
            "payment_bank": "Сбербанк", "payment_recipient": "SilentSink Swap", "payment_details": "2202200000001234",
        })
        self.assertEqual(self.order_row(token)["status"], "awaiting_fiat_payment")
        # USDT ERC20: чек в формате PDF принимается, если начинается с %PDF-.
        r = self.post_proof(token, receipt=b"%PDF-1.4\n" + b"0" * 100, filename="receipt.pdf")
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True)[:300])
        self.assertEqual(self.order_row(token)["status"], "under_review")
        # Для ERC20 хэш выплаты должен быть 0x + 64 hex.
        self.post_form(f"/admin/orders/{oid}/action", {"action": "confirm_receipt"})
        self.post_form(f"/admin/orders/{oid}/action", {"action": "complete", "payout_tx_hash": TRON_TX})
        self.assertEqual(self.order_row(token)["status"], "processing")
        self.post_form(f"/admin/orders/{oid}/action", {"action": "complete", "payout_tx_hash": ETH_TX})
        self.assertEqual(self.order_row(token)["status"], "completed")

    def test_proof_requires_csrf(self):
        self.refresh_csrf()
        token = self.create_order(self.buy_payload())["token"]
        r = self.post_proof(token, csrf=False)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["error"]["code"], "bad_request")

    def test_expired_quote_on_proof(self):
        self.refresh_csrf()
        token = self.create_order(self.buy_payload())["token"]
        oid = self.order_row(token)["id"]
        self.login_admin()
        self.post_form(f"/admin/orders/{oid}/requisites", {
            "payment_bank": "Сбербанк", "payment_recipient": "SilentSink Swap", "payment_details": "2202200000001234",
        })
        with database.db_session() as conn:
            conn.execute("UPDATE orders SET quote_expires_at = '2020-01-01T00:00:00+00:00' WHERE id = ?", (oid,))
        r = self.post_proof(token)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["error"]["code"], "quote_expired")
        r = self.post_json(f"/api/orders/{token}/refresh-quote", {}, expect=200)
        self.assertFalse(r.get_json()["order"]["is_expired"])
        r = self.post_proof(token)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.order_row(token)["status"], "under_review")


class TelegramWebAppTest(AppTestCase):
    def init_headers(self, user=None, start_param=None):
        init = sign_init_data(user or TG_USER, BOT_TOKEN, **({"start_param": start_param} if start_param else {}))
        return {"X-Telegram-Init-Data": init}

    def test_webapp_requires_valid_init_data(self):
        r = self.client.get("/api/webapp/me")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.get_json()["error"]["code"], "telegram_auth_failed")
        r = self.client.get("/api/webapp/me", headers={"X-Telegram-Init-Data": "auth_date=1&user=%7B%7D&hash=bad"})
        self.assertEqual(r.status_code, 401)
        r = self.client.get("/api/webapp/orders")
        self.assertEqual(r.status_code, 401)
        r = self.client.post("/api/webapp/link", json={"token": "x"})
        self.assertEqual(r.status_code, 401)
        # Чужой токен бота тоже не подходит.
        bad = sign_init_data(TG_USER, "999:OTHER")
        r = self.client.get("/api/webapp/me", headers={"X-Telegram-Init-Data": bad})
        self.assertEqual(r.status_code, 401)

    def test_webapp_me_and_order_creation_without_csrf(self):
        r = self.client.get("/api/webapp/me", headers=self.init_headers())
        self.assertEqual(r.status_code, 200)
        user = r.get_json()["user"]
        self.assertEqual(user["id"], TG_USER["id"])
        self.assertEqual(user["username"], "ivan_test")
        self.assertNotIn("initData", json.dumps(r.get_json()))

        # Заявка из Mini App: CSRF не нужен, контакты можно не указывать.
        payload = self.sell_payload(contact_telegram="", contact_email="", customer_name="Иван из ТГ")
        r = self.client.post("/api/orders", json=payload, headers=self.init_headers(), content_type="application/json")
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True)[:400])
        o = r.get_json()["order"]
        self.assertTrue(o["telegram_linked"])
        self.assertEqual(o["customer_name"], "Иван из ТГ")
        token = r.get_json()["token"]

        r = self.client.get("/api/webapp/orders", headers=self.init_headers())
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x["order_number"] for x in r.get_json()["orders"]], [o["order_number"]])
        # Другой пользователь не видит чужую заявку.
        r = self.client.get("/api/webapp/orders", headers=self.init_headers(TG_OTHER))
        self.assertEqual(r.get_json()["orders"], [])
        # /api/my-orders с initData тоже возвращает заявки пользователя.
        r = self.client.get("/api/my-orders", headers=self.init_headers())
        self.assertEqual(len(r.get_json()["orders"]), 1)

    def test_webapp_link_flow(self):
        self.refresh_csrf()
        token = self.create_order(self.sell_payload())["token"]
        # Без CSRF, но с валидным initData — привязка проходит.
        r = self.client.post("/api/webapp/link", json={"token": token}, headers=self.init_headers())
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True)[:300])
        self.assertTrue(r.get_json()["order"]["telegram_linked"])
        self.assertEqual(self.order_row(token)["telegram_id"], TG_USER["id"])

        # Повторная привязка тем же пользователем идемпотентна.
        r = self.client.post("/api/webapp/link", json={"token": token}, headers=self.init_headers())
        self.assertEqual(r.status_code, 200)
        # Другой пользователь получает 409.
        r = self.client.post("/api/webapp/link", json={"token": token}, headers=self.init_headers(TG_OTHER))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["error"]["code"], "already_linked")
        # Пустой токен.
        r = self.client.post("/api/webapp/link", json={"token": ""}, headers=self.init_headers())
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.get_json()["error"]["code"], "token_required")
        # Несуществующий токен.
        r = self.client.post("/api/webapp/link", json={"token": "missing"}, headers=self.init_headers())
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.get_json()["error"]["code"], "not_found")
        # Events содержат запись о привязке Telegram.
        events = orders.get_events(self.order_row(token)["id"])
        self.assertTrue(any("Telegram-аккаунт привязан" in e["message"] for e in events))

    def test_invalid_init_data_cannot_bypass_csrf(self):
        r = self.client.post(
            "/api/orders", json=self.sell_payload(),
            headers={"X-Telegram-Init-Data": "auth_date=1&user=%7B%7D&hash=bad"},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["error"]["code"], "bad_request")

    def test_orders_page_and_receipt_access(self):
        self.refresh_csrf()
        token = self.create_order(self.sell_payload())["token"]
        r = self.client.get("/orders")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn(self.order_row(token)["order_number"], html)
        self.assertIn(f"/order/{token}", html)
        r = self.client.get("/api/my-orders")
        self.assertEqual([o["public_token"] for o in r.get_json()["orders"]], [token])


class AdminAuthTest(AppTestCase):
    def test_admin_requires_login(self):
        r = self.client.get("/admin")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/admin/login", r.headers["Location"])
        r = self.client.get("/admin/orders")
        self.assertEqual(r.status_code, 302)
        r = self.client.get("/admin/settings")
        self.assertEqual(r.status_code, 302)
        r = self.client.post("/admin/settings/password", data={"csrf_token": "x"})
        self.assertEqual(r.status_code, 400)

    def test_login_wrong_and_correct(self):
        page = self.client.get("/admin/login")
        self.assertEqual(page.status_code, 200)
        token = csrf_from_html(page.get_data(as_text=True))
        r = self.client.post("/admin/login", data={"csrf_token": token, "login": "admin", "password": "wrong"})
        self.assertEqual(r.status_code, 401)
        r = self.client.get("/admin")
        self.assertEqual(r.status_code, 302)

        r = self.client.post("/admin/login", data={"csrf_token": token, "login": "admin", "password": "test-admin-pass", "next": "https://evil.example/"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/admin"))

    def test_login_next_and_logout(self):
        page = self.client.get("/admin/orders")
        self.assertEqual(page.status_code, 302)
        self.assertIn("next=", page.headers["Location"])
        page = self.client.get("/admin/login?next=/admin/orders")
        token = csrf_from_html(page.get_data(as_text=True))
        r = self.client.post("/admin/login", data={"csrf_token": token, "login": "admin", "password": "test-admin-pass", "next": "/admin/orders"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/admin/orders"))
        page = self.client.get("/admin/orders")
        self.assertEqual(page.status_code, 200)
        self.csrf = csrf_from_html(page.get_data(as_text=True))

        r = self.post_form("/admin/logout", {})
        self.assertEqual(r.status_code, 302)
        r = self.client.get("/admin")
        self.assertEqual(r.status_code, 302)

    def test_admin_logout_invalidates_old_session_cookie(self):
        # Кража/сохранение cookie до выхода не должна давать доступ после logout.
        self.login_admin()
        with self.client.session_transaction() as sess:
            stolen = dict(sess)
        self.assertIn("admin_nonce", stolen)
        self.post_form("/admin/logout", {})

        replay = self.app.test_client()
        with replay.session_transaction() as sess:
            sess.update(stolen)
        r = replay.get("/admin")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/admin/login", r.headers["Location"])
        # И мутирующий запрос со старой сессией тоже отклоняется.
        page = replay.get("/admin/login")
        token = csrf_from_html(page.get_data(as_text=True))
        r = replay.post("/admin/settings/pricing", data={
            "csrf_token": token, "fee_percent": "1", "min_order_usd": "1", "max_order_usd": "100",
        })
        self.assertEqual(r.status_code, 302)
        self.assertIn("/admin/login", r.headers["Location"])
        self.assertEqual(runtime_settings.get_fee_percent(), config.FEE_PERCENT)

    def test_admin_pages_render(self):
        self.login_admin()
        for path in ("/admin", "/admin/orders", "/admin/orders?group=active", "/admin/settings", "/admin/feed", "/admin/support"):
            with self.subTest(path=path):
                r = self.client.get(path)
                self.assertEqual(r.status_code, 200, path)
        r = self.client.get("/admin/feed")
        self.assertTrue(r.get_json()["ok"])
        r = self.client.get("/admin/orders/999999")
        self.assertEqual(r.status_code, 404)

    def test_settings_wallets(self):
        self.login_admin()
        settings_html = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertIn("Адреса для приёма", settings_html)
        # Невалидные адреса отклоняются все сразу.
        r = self.post_form("/admin/settings/wallets", {
            "wallet_USDT_TRC20": USDT_TRC20_WALLET,
            "wallet_USDT_TON": "bad-ton-address",
            "wallet_BTC_Bitcoin": BTC_WALLET,
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(orders.get_default_wallet("USDT", "TRC20"), "")
        self.assertEqual(orders.get_default_wallet("BTC", "Bitcoin"), "")
        page = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertIn("не сохранены", page)

        wallets = {
            "wallet_USDT_TRC20": USDT_TRC20_WALLET,
            "wallet_USDT_TON": USDT_TON_WALLET,
            "wallet_USDT_ERC20": ETH_WALLET,
            "wallet_USDT_BEP20": ETH_WALLET,
            "wallet_BTC_Bitcoin": BTC_WALLET,
            "wallet_ETH_ERC20": "0x" + "b" * 40,
            "wallet_GRAM_TON": USDT_TON_WALLET,
            "wallet_TRX_TRC20": USDT_TRC20_WALLET,
            "wallet_SOL_Solana": SOL_WALLET,
            "wallet_BNB_BEP20": ETH_WALLET,
            "wallet_XMR_Monero": XMR_WALLET,
            "wallet_ZEC_Zcash": ZEC_WALLET,
            "wallet_LTC_Litecoin": LTC_WALLET,
        }
        r = self.post_form("/admin/settings/wallets", wallets)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(orders.get_default_wallet("USDT", "TRC20"), USDT_TRC20_WALLET)
        self.assertEqual(orders.get_default_wallet("USDT", "TON"), USDT_TON_WALLET)
        self.assertEqual(orders.get_default_wallet("BTC", "Bitcoin"), BTC_WALLET)
        self.assertEqual(orders.get_default_wallet("GRAM", "TON"), USDT_TON_WALLET)
        self.assertEqual(orders.missing_wallet_settings(), [])
        # Очистка адреса (форма отправляет все поля, одно из них пустое).
        cleared = dict(wallets)
        cleared["wallet_BTC_Bitcoin"] = ""
        self.post_form("/admin/settings/wallets", cleared)
        self.assertEqual(orders.get_default_wallet("BTC", "Bitcoin"), "")
        self.assertEqual(orders.get_default_wallet("USDT", "TRC20"), USDT_TRC20_WALLET)
        self.assertEqual(len(orders.missing_wallet_settings()), 1)

    def test_settings_telegram_and_link_code(self):
        self.login_admin()
        r = self.post_form("/admin/settings/telegram", {"telegram_admin_id": "abc"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(database.get_admin_chat_id(), "")
        r = self.post_form("/admin/settings/telegram", {"telegram_admin_id": ADMIN_CHAT})
        self.assertEqual(database.get_admin_chat_id(), ADMIN_CHAT)
        # Очистка поля → пусто (env ADMIN_TELEGRAM_ID в тестах пуст).
        self.post_form("/admin/settings/telegram", {"telegram_admin_id": ""})
        self.assertEqual(database.get_admin_chat_id(), "")
        old_code = database.get_admin_link_code()
        self.post_form("/admin/settings/link-code", {})
        new_code = database.get_admin_link_code()
        self.assertNotEqual(old_code, new_code)
        self.assertTrue(new_code)
        page = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertIn("t.me/shadow_test_bot?start=admin_" + new_code, page)

    def test_password_change(self):
        self.login_admin()
        # Неверный текущий пароль.
        self.post_form("/admin/settings/password", {
            "current_password": "wrong", "new_password": "new-very-long-pass", "new_password_confirm": "new-very-long-pass",
        })
        with database.db_session() as conn:
            row = conn.execute("SELECT password_hash FROM admin_users WHERE login = 'admin'").fetchone()
        from werkzeug.security import check_password_hash
        self.assertTrue(check_password_hash(row["password_hash"], "test-admin-pass"))

        # Короткий, несовпадающий, совпадающий с текущим.
        for payload in (
            {"current_password": "test-admin-pass", "new_password": "short", "new_password_confirm": "short"},
            {"current_password": "test-admin-pass", "new_password": "new-very-long-pass", "new_password_confirm": "another-long-pass"},
            {"current_password": "test-admin-pass", "new_password": "test-admin-pass", "new_password_confirm": "test-admin-pass"},
        ):
            self.post_form("/admin/settings/password", payload)
            with database.db_session() as conn:
                row = conn.execute("SELECT password_hash FROM admin_users WHERE login = 'admin'").fetchone()
            self.assertTrue(check_password_hash(row["password_hash"], "test-admin-pass"))

        self.post_form("/admin/settings/password", {
            "current_password": "test-admin-pass", "new_password": "new-very-long-pass", "new_password_confirm": "new-very-long-pass",
        })
        with database.db_session() as conn:
            row = conn.execute("SELECT password_hash FROM admin_users WHERE login = 'admin'").fetchone()
        self.assertTrue(check_password_hash(row["password_hash"], "new-very-long-pass"))

        # Старый пароль больше не работает, новый — работает.
        client2 = self.app.test_client()
        token = csrf_from_html(client2.get("/admin/login").get_data(as_text=True))
        r = client2.post("/admin/login", data={"csrf_token": token, "login": "admin", "password": "test-admin-pass"})
        self.assertEqual(r.status_code, 401)
        token = csrf_from_html(client2.get("/admin/login").get_data(as_text=True))
        r = client2.post("/admin/login", data={"csrf_token": token, "login": "admin", "password": "new-very-long-pass"})
        self.assertEqual(r.status_code, 302)

    def test_rates_refresh_endpoint(self):
        self.login_admin()
        # StaticRateService.refresh_async возвращает False → «уже выполняется».
        r = self.client.post("/admin/rates/refresh", headers={"X-CSRF-Token": self.csrf, "X-Requested-With": "fetch"})
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertFalse(data["started"])
        self.assertTrue(data["old_updated_at"])
        # Обычный form-POST → редирект.
        r = self.post_form("/admin/rates/refresh", {})
        self.assertEqual(r.status_code, 302)

    def test_admin_orders_search_and_filters(self):
        self.refresh_csrf()
        t1 = self.create_order(self.sell_payload())["order"]
        t2 = self.create_order(self.buy_payload(customer_name="Уникум Поисковый", contact_email="uniq@example.com"))["order"]
        self.login_admin()
        html = self.client.get("/admin/orders?q=Уникум").get_data(as_text=True)
        self.assertIn(t2["order_number"], html)
        self.assertNotIn(t1["order_number"], html)
        html = self.client.get("/admin/orders?q=uniq@example.com").get_data(as_text=True)
        self.assertIn(t2["order_number"], html)
        html = self.client.get("/admin/orders?q=%D0%9D%D0%B5%D1%82%D1%83").get_data(as_text=True)
        self.assertNotIn(t1["order_number"], html)
        html = self.client.get("/admin/orders?q=%25").get_data(as_text=True)
        self.assertNotIn(t1["order_number"], html)
        self.assertNotIn(t2["order_number"], html)
        html = self.client.get("/admin/orders?group=nope&page=-5").get_data(as_text=True)
        self.assertIn(t1["order_number"], html)
        self.assertIn(t2["order_number"], html)


class OutboxTest(AppTestCase):
    def test_process_pending_notifications(self):
        self.refresh_csrf()
        database.set_setting("telegram_admin_id", ADMIN_CHAT)
        self.create_order(self.sell_payload())
        pending = self.notifications_for(ADMIN_CHAT)
        self.assertEqual(len(pending), 1)

        sent_calls = []

        def good_send(chat_id, text, markup=None):
            sent_calls.append((chat_id, text, markup))
            return {"message_id": 501}

        sent, failed = notifications.process_pending_notifications(good_send)
        self.assertEqual((sent, failed), (1, 0))
        self.assertEqual(sent_calls[0][0], ADMIN_CHAT)
        self.assertIsInstance(sent_calls[0][2], dict)
        row = self.notifications_for(ADMIN_CHAT)[0]
        self.assertEqual(row["status"], "sent")
        self.assertEqual(row["telegram_message_id"], 501)
        self.assertTrue(row["sent_at"])
        # Повторный вызов ничего не отправляет.
        self.assertEqual(notifications.process_pending_notifications(good_send), (0, 0))

    def test_retry_and_permanent_failure(self):
        self.refresh_csrf()
        database.set_setting("telegram_admin_id", ADMIN_CHAT)
        self.create_order(self.sell_payload())
        nid = self.notifications_for(ADMIN_CHAT)[0]["id"]

        def temp_fail(chat_id, text, markup=None):
            raise RuntimeError("timed out")

        sent, failed = notifications.process_pending_notifications(temp_fail)
        self.assertEqual((sent, failed), (0, 1))
        row = self.notifications_for(ADMIN_CHAT)[0]
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 1)
        self.assertIn("timed out", row["error"])
        self.assertGreater(row["next_attempt_ts"], time.time())

        # Сразу после ошибки повтор не выполняется (backoff).
        self.assertEqual(notifications.process_pending_notifications(temp_fail), (0, 0))

        # После сброса времени попытки — permanent-ошибка переводит в failed.
        with database.db_session() as conn:
            conn.execute("UPDATE notifications SET next_attempt_ts = 0 WHERE id = ?", (nid,))

        def blocked(chat_id, text, markup=None):
            raise RuntimeError("Forbidden: bot was blocked by the user")

        sent, failed = notifications.process_pending_notifications(blocked)
        self.assertEqual((sent, failed), (0, 1))
        row = self.notifications_for(ADMIN_CHAT)[0]
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["attempts"], 2)

    def test_send_returning_not_ok_counts_as_failure(self):
        self.refresh_csrf()
        database.set_setting("telegram_admin_id", ADMIN_CHAT)
        self.create_order(self.sell_payload())
        sent, failed = notifications.process_pending_notifications(lambda *a: {"ok": False, "description": "Bad Request"})
        self.assertEqual((sent, failed), (0, 1))
        row = self.notifications_for(ADMIN_CHAT)[0]
        self.assertEqual(row["attempts"], 1)

    def test_no_admin_chat_still_writes_feed(self):
        self.refresh_csrf()
        self.assertEqual(database.get_admin_chat_id(), "")
        self.create_order(self.sell_payload())
        with database.db_session() as conn:
            count = conn.execute("SELECT COUNT(*) AS c FROM notifications").fetchone()["c"]
        self.assertEqual(count, 0)
        feed = self.feed_text()
        self.assertIn("Новая заявка", feed)
        record = json.loads(feed.splitlines()[0])
        self.assertEqual(record["chat_id"], "")
        self.assertTrue(record["has_button"])

    def test_long_message_truncated(self):
        long_text = "x" * 5000
        nid = notifications.enqueue("123", long_text)
        with database.db_session() as conn:
            row = conn.execute("SELECT text FROM notifications WHERE id = ?", (nid,)).fetchone()
        self.assertLessEqual(len(row["text"]), notifications.MAX_MESSAGE_LEN)
        self.assertTrue(row["text"].endswith("…"))


class SwapAndSupportTest(AppTestCase):
    def test_swap_usdt_btc_cycle(self):
        self.refresh_csrf()
        orders.set_default_wallet("USDT", "TRC20", USDT_TRC20_WALLET)
        payload = {
            "direction": "swap", "asset": "USDT", "network": "TRC20",
            "receive_asset": "BTC", "receive_network": "Bitcoin",
            "amount": "40000", "accept_terms": "1", "accept_rules": "1",
            "customer_name": "Иван Обмен", "contact_telegram": "@swap_user",
            "payout_wallet": BTC_WALLET,
        }
        data = self.create_order(payload)
        order = data["order"]
        self.assertEqual(order["direction"], "swap")
        self.assertEqual(order["pair_label"], "USDT → BTC")
        self.assertEqual(order["amount_receive"], "0.95")
        self.assertEqual(order["status"], "awaiting_tx")
        self.assertEqual(order["deposit_address"], USDT_TRC20_WALLET)
        token = data["token"]
        r = self.post_json(f"/api/orders/{token}/tx", {"tx_hash": "a" * 64}, expect=200)
        self.assertEqual(r.get_json()["order"]["status"], "under_review")
        self.login_admin()
        oid = self.order_row(token)["id"]
        r = self.post_form(f"/admin/orders/{oid}/action", {"action": "confirm_receipt"})
        self.assertEqual(r.status_code, 302)
        r = self.post_form(f"/admin/orders/{oid}/action", {
            "action": "complete", "payout_tx_hash": "b" * 64,
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.order_row(token)["status"], "completed")
        self.assertEqual(self.order_row(token)["payout_tx_hash"], "b" * 64)

    def test_support_chat_stays_in_mini_app(self):
        user = self.app.test_client()
        user_page = user.get("/")
        user_csrf = csrf_from_html(user_page.get_data(as_text=True))
        r = user.post("/api/support", json={"body": "Здравствуйте, вопрос по заявке"},
                      headers={"X-CSRF-Token": user_csrf})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True)[:300])
        messages = r.get_json()["messages"]
        self.assertEqual(messages[-1]["body"], "Здравствуйте, вопрос по заявке")
        self.assertEqual(messages[-1]["sender"], "user")
        self.login_admin()
        page = self.client.get("/admin/support")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Здравствуйте, вопрос по заявке", page.get_data(as_text=True))
        import support
        thread = support.list_threads(1)[0]
        r = self.post_form(f"/admin/support/{thread['id']}/reply", {"body": "Ответ оператора"})
        self.assertEqual(r.status_code, 302)
        data = user.get("/api/support").get_json()
        self.assertTrue(any(m["sender"] == "admin" and m["body"] == "Ответ оператора" for m in data["messages"]))
        with database.db_session() as conn:
            user_notes = conn.execute(
                "SELECT COUNT(*) AS c FROM notifications WHERE text LIKE ?",
                ("%Ответ оператора%",),
            ).fetchone()["c"]
        self.assertEqual(user_notes, 0)


class BrandingTest(AppTestCase):
    def test_custom_app_name_on_site_admin_and_health(self):
        old_name = config.APP_NAME
        old_operator = self.app.config.get("OPERATOR_NAME")
        config.APP_NAME = "Nova Exchange"
        self.app.config["OPERATOR_NAME"] = "Nova Exchange"
        try:
            r = self.client.get("/")
            self.assertEqual(r.status_code, 200)
            html = r.get_data(as_text=True)
            self.assertIn("<title>Обмен — Nova Exchange</title>", html)
            self.assertIn('<meta property="og:title" content="Nova Exchange — курс на экране">', html)
            self.assertIn('<span class="brand-word">Nova<em> Exchange</em></span>', html)
            self.assertNotIn("SilentSink Swap", html)

            page = self.client.get("/rules").get_data(as_text=True)
            self.assertIn("Как проходит обмен в Nova Exchange", page)
            self.assertNotIn("SilentSink Swap", page)

            login = self.client.get("/admin/login").get_data(as_text=True)
            self.assertIn("<title>Вход администратора · Nova Exchange</title>", login)
            self.assertIn('<span class="brand-word">Nova<em> Exchange</em></span>', login)
            self.assertIn("Nova Exchange Admin", login)
            self.assertNotIn("SilentSink Swap", login)

            self.login_admin()
            admin_page = self.client.get("/admin").get_data(as_text=True)
            self.assertIn("NOVA EXCHANGE · ADMIN", admin_page)
            self.assertIn('<span class="brand-word">Nova<em> Exchange</em></span>', admin_page)
            self.assertNotIn("SilentSink Swap", admin_page)

            self.assertEqual(self.client.get("/healthz").get_json()["app"], "Nova Exchange")
        finally:
            config.APP_NAME = old_name
            self.app.config["OPERATOR_NAME"] = old_operator

    def test_custom_app_name_in_order_pages(self):
        old_name = config.APP_NAME
        old_operator = self.app.config.get("OPERATOR_NAME")
        config.APP_NAME = "Nova Exchange"
        self.app.config["OPERATOR_NAME"] = "Nova Exchange"
        try:
            self.refresh_csrf()
            data = self.create_order(self.sell_payload())
            order = data["order"]
            page = self.client.get(f"/order/{data['token']}").get_data(as_text=True)
            self.assertIn(f"Заявка {order['order_number']} · Nova Exchange", page)
            self.assertIn("на обмен USDT и RUB в Nova Exchange", page)
            self.assertNotIn("SilentSink Swap", page)
            mine = self.client.get("/orders").get_data(as_text=True)
            self.assertIn("<title>Мои заявки — Nova Exchange</title>", mine)
            self.assertNotIn("SilentSink Swap", mine)
        finally:
            config.APP_NAME = old_name
            self.app.config["OPERATOR_NAME"] = old_operator

    def test_quote_ttl_label_matches_config(self):
        old_ttl = config.QUOTE_TTL_MINUTES
        config.QUOTE_TTL_MINUTES = 21
        try:
            html = self.client.get("/terms").get_data(as_text=True)
            self.assertIn("Он фиксируется на 21 минуту.", html)
            self.assertNotIn("на 21 минут.", html)
        finally:
            config.QUOTE_TTL_MINUTES = old_ttl


class ConfigTest(unittest.TestCase):
    def test_brand_helpers(self):
        self.assertEqual(config.clean_app_name("  Nova   Exchange "), "Nova Exchange")
        self.assertEqual(config.clean_app_name("   "), "SilentSink Swap")
        self.assertEqual(config.clean_app_name("x" * 100), "x" * 64)
        self.assertEqual(config.split_brand_name("ShadowEchange"), ("Shadow", "Echange"))
        self.assertEqual(config.split_brand_name("Nova Exchange"), ("Nova", "Exchange"))
        self.assertEqual(config.split_brand_name("NovaSwap"), ("Nova", "Swap"))
        self.assertEqual(config.split_brand_name("Nova-Exchange"), ("Nova", "Exchange"))
        self.assertEqual(config.split_brand_name("Aurora"), ("Aurora", ""))
        self.assertEqual(config.minutes_label(15), "15 минут")
        self.assertEqual(config.minutes_label(21), "21 минуту")
        self.assertEqual(config.minutes_label(22), "22 минуты")
        self.assertEqual(config.minutes_label(11), "11 минут")
        self.assertEqual(config.order_prefix("ShadowEchange"), "SE")
        self.assertEqual(config.order_prefix("SilentSink Swap"), "SS")
        self.assertEqual(config.order_prefix("Aurora"), "AU")

    def test_url_validation_for_telegram_buttons(self):
        self.assertEqual(config.clean_https_url("https://silentsink.hostless.app/mini/"),
                         "https://silentsink.hostless.app/mini")
        self.assertEqual(config.clean_https_url(' "https://silentsink.hostless.app/mini" '),
                         "https://silentsink.hostless.app/mini")
        bad_values = (
            "", "••••", "https://", "http://silentsink.hostless.app/mini",
            "https://ваш-домен/mini", "https://bad host/mini", "https://localhost/mini",
            "https://-bad.app/mini", "https://silentsink.hostless.app:99999/mini",
            "https://user:pass@silentsink.hostless.app/mini", "javascript:alert(1)",
        )
        for bad in bad_values:
            with self.subTest(bad=bad):
                self.assertEqual(config.clean_https_url(bad), "")
        self.assertEqual(config.clean_http_url("http://shadow.example/mini"), "http://shadow.example/mini")
        self.assertEqual(config.clean_http_url("not a url"), "")

    def test_banner_default_matches_project_settings(self):
        from scripts import render_bot_art
        old = (config.APP_NAME, config.FEE_PERCENT, config.QUOTE_TTL_MINUTES, config.MIN_ORDER_USD, config.MAX_ORDER_USD)
        config.APP_NAME, config.FEE_PERCENT, config.QUOTE_TTL_MINUTES = "SilentSink Swap", Decimal("5"), 15
        config.MIN_ORDER_USD, config.MAX_ORDER_USD = Decimal("20"), Decimal("50000")
        try:
            html = render_bot_art.build_banner_html()
        finally:
            (config.APP_NAME, config.FEE_PERCENT, config.QUOTE_TTL_MINUTES, config.MIN_ORDER_USD, config.MAX_ORDER_USD) = old
        self.assertIn('<span class="w1">SilentSink</span><span class="w2">Swap</span>', html)
        self.assertIn("5% уже включены в курс", html)
        self.assertIn("Курс зафиксирован на 15 минут", html)
        self.assertIn("Лимит $20–$50&nbsp;000", html)
        self.assertNotIn("12%", html)
        self.assertNotIn("30 минут", html)
        self.assertNotIn("{{", html)

    def test_banner_context_follows_config(self):
        from scripts import render_bot_art
        old = (config.APP_NAME, config.FEE_PERCENT, config.QUOTE_TTL_MINUTES, config.MIN_ORDER_USD, config.MAX_ORDER_USD)
        config.APP_NAME = "Nova Exchange"
        config.FEE_PERCENT = Decimal("7.5")
        config.QUOTE_TTL_MINUTES = 21
        config.MIN_ORDER_USD = Decimal("10")
        config.MAX_ORDER_USD = Decimal("250000")
        try:
            ctx = render_bot_art.banner_context()
            html = render_bot_art.build_banner_html()
        finally:
            (config.APP_NAME, config.FEE_PERCENT, config.QUOTE_TTL_MINUTES, config.MIN_ORDER_USD, config.MAX_ORDER_USD) = old
        self.assertEqual(ctx["wordmark_lines"], '<span class="w1">Nova</span><span class="w2">Exchange</span>')
        self.assertEqual(ctx["fee_percent"], "7,5")
        self.assertEqual(ctx["quote_ttl"], "21 минуту")
        self.assertEqual(ctx["max_usd"], "250&nbsp;000")
        self.assertIn("7,5% уже включены в курс", html)
        self.assertIn("Курс зафиксирован на 21 минуту", html)
        self.assertIn("Лимит $10–$250&nbsp;000", html)
        self.assertIn(render_bot_art.FONTS_DIR.as_uri(), html)
        self.assertNotIn("{{", html)

    def test_empty_instance_dir_env_falls_back_to_default(self):
        # Пустое значение SHADOW_INSTANCE_DIR (как в .env.example) не должно превращаться в текущий каталог.
        from pathlib import Path
        import config
        base = str(Path(tempfile.gettempdir()) / "shadow-base")
        self.assertEqual(config.resolve_instance_dir("", base), Path(base) / "instance")
        self.assertEqual(config.resolve_instance_dir("   ", base), Path(base) / "instance")
        self.assertEqual(config.resolve_instance_dir(None, base), Path(base) / "instance")
        self.assertEqual(config.resolve_instance_dir("/var/shadow", base), Path("/var/shadow").resolve())


class GeoDefaultTest(AppTestCase):
    def setUp(self):
        super().setUp()
        geo.clear_cache()
        self.addCleanup(geo.clear_cache)

    def prefill_fiat(self, resp):
        html = resp.get_data(as_text=True)
        match = re.search(r"window\.__PREFILL__ = (\{.*?\});", html)
        self.assertIsNotNone(match)
        return json.loads(match.group(1))["fiat"]

    def test_default_fiat_by_country(self):
        cases = [
            ("KZ", "KZT", "178.89.0.1"),
            ("KG", "KGS", "8.8.8.8"),
            ("DE", "RUB", "1.1.1.1"),
            (None, "RUB", "2.2.2.2"),
        ]
        for country, expected, ip in cases:
            with self.subTest(country=country):
                with mock.patch.object(geo, "lookup_country", return_value=country) as lookup:
                    resp = self.client.get("/", headers={"X-Forwarded-For": ip})
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(self.prefill_fiat(resp), expected)
                lookup.assert_called_once_with(ip)

    def test_explicit_fiat_overrides_ip_default(self):
        with mock.patch.object(geo, "lookup_country", return_value="KZ") as lookup:
            resp = self.client.get("/?fiat=RUB", headers={"X-Forwarded-For": "178.89.0.1"})
        self.assertEqual(self.prefill_fiat(resp), "RUB")
        lookup.assert_not_called()

        with mock.patch.object(geo, "lookup_country", return_value="KZ") as lookup:
            resp = self.client.get("/?fiat=KGS", headers={"X-Forwarded-For": "178.89.0.1"})
        self.assertEqual(self.prefill_fiat(resp), "KGS")
        lookup.assert_not_called()

    def test_forwarded_header_priority(self):
        with mock.patch.object(geo, "lookup_country", return_value="KZ") as lookup:
            self.client.get("/", headers={"CF-Connecting-IP": "178.89.0.10", "X-Forwarded-For": "8.8.8.8"})
        lookup.assert_called_once_with("178.89.0.10")

    def test_lookup_country_private_ips_and_errors(self):
        with mock.patch.object(geo.requests, "get") as get:
            self.assertIsNone(geo.lookup_country("127.0.0.1"))
            self.assertIsNone(geo.lookup_country("192.168.1.5"))
            self.assertEqual(geo.default_fiat_for_ip("10.0.0.1"), "RUB")
            get.assert_not_called()

        geo.clear_cache()
        with mock.patch.object(geo.requests, "get", side_effect=geo.requests.Timeout("timed out")):
            self.assertIsNone(geo.lookup_country("8.8.8.8"))
            self.assertEqual(geo.default_fiat_for_ip("8.8.4.4"), "RUB")

    def test_lookup_country_caches_result(self):
        response = mock.Mock(ok=True)
        response.json.return_value = {"success": True, "country_code": "KZ"}
        with mock.patch.object(geo.requests, "get", return_value=response) as get:
            self.assertEqual(geo.lookup_country("178.89.0.1"), "KZ")
            self.assertEqual(geo.lookup_country("178.89.0.1"), "KZ")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(geo.fiat_for_country("kz"), "KZT")
        self.assertEqual(geo.fiat_for_country("KG"), "KGS")
        self.assertEqual(geo.fiat_for_country("EU"), "RUB")


class PrivateSiteTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.app.config["PRIVATE_SITE"] = True
        self.app.config["ACCESS_PASSWORD"] = ""
        self.addCleanup(security.reset_login_failures, "site:127.0.0.1")

    def tg_headers(self, user=None):
        return {"X-Telegram-Init-Data": sign_init_data(user or TG_USER, BOT_TOKEN)}

    def test_pages_open_without_gate_but_api_is_protected(self):
        # HTML открывается сразу, без заглушки «Проверяем доступ» — важно для Telegram Web (iframe).
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Обмен фиата и криптовалюты", html)
        self.assertNotIn("Доступ к обмену открыт только", html)
        self.assertNotIn("Проверяем доступ", html)
        self.assertIn('"private_site": true', html)

        # Данные и действия закрыты на уровне API до входа через Telegram initData или пароль.
        rates_resp = self.client.get("/api/rates")
        self.assertEqual(rates_resp.status_code, 401)
        self.assertEqual(rates_resp.get_json()["error"]["code"], "access_denied")
        self.assertEqual(self.client.post("/api/quote", data={"direction": "sell"}).status_code, 401)

        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.get("/admin/login").status_code, 200)
        self.assertEqual(self.client.get("/static/css/style.css").status_code, 200)
        # Ссылки-токены на заявки остаются доступны как capability URL.
        self.assertEqual(self.client.get("/order/missing-token").status_code, 404)
        self.assertEqual(self.client.get("/api/orders/missing-token").status_code, 404)
        # /unlock показывает форму входа (заглушка только по прямому адресу).
        unlock_page = self.client.get("/unlock")
        self.assertEqual(unlock_page.status_code, 200)
        self.assertIn("Доступ к обмену открыт только", unlock_page.get_data(as_text=True))
        # /order/new — страница открывается, но API создания заявки закрыт.
        new_page = self.client.get("/order/new?direction=sell&fiat=RUB")
        self.assertEqual(new_page.status_code, 200)
        self.assertEqual(self.client.get("/api/rates").status_code, 401)

    def test_init_data_grants_access(self):
        self.assertEqual(self.client.get("/api/rates").status_code, 401)
        bad = {"X-Telegram-Init-Data": "auth_date=1&user=%7B%7D&hash=bad"}
        self.assertEqual(self.client.get("/api/rates", headers=bad).status_code, 401)
        self.assertEqual(self.client.get("/api/rates", headers=self.tg_headers()).status_code, 200)

        access = self.client.post("/api/webapp/access", headers=self.tg_headers())
        self.assertEqual(access.status_code, 200)
        self.assertTrue(access.get_json()["ok"])
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn("Обмен фиата и криптовалюты", html)
        self.assertNotIn("Доступ к обмену открыт только", html)
        self.assertEqual(self.client.get("/api/rates").status_code, 200)

        denied = self.client.post("/api/webapp/access", headers=bad)
        self.assertEqual(denied.status_code, 401)

    def test_password_unlock(self):
        self.app.config["ACCESS_PASSWORD"] = "open-sesame"
        gate = self.client.get("/unlock").get_data(as_text=True)
        self.assertIn('name="password"', gate)
        token = csrf_from_html(gate)
        wrong = self.client.post("/unlock", data={"csrf_token": token, "password": "wrong", "next": "/"})
        self.assertEqual(wrong.status_code, 403)
        self.assertIn("Неверный пароль", wrong.get_data(as_text=True))
        self.assertEqual(self.client.get("/api/rates").status_code, 401)

        security.reset_login_failures("site:127.0.0.1")
        token = csrf_from_html(self.client.get("/unlock").get_data(as_text=True))
        good = self.client.post(
            "/unlock", data={"csrf_token": token, "password": "open-sesame", "next": "/terms"},
            follow_redirects=False,
        )
        self.assertEqual(good.status_code, 302)
        self.assertTrue(good.headers["Location"].endswith("/terms"))
        self.assertIn("Условия", self.client.get("/terms").get_data(as_text=True))
        self.assertEqual(self.client.get("/api/rates").status_code, 200)

    def test_admin_login_works_without_site_access(self):
        self.login_admin()
        self.assertEqual(self.client.get("/admin").status_code, 200)

    def test_order_page_hides_link_text(self):
        self.client.post("/api/webapp/access", headers=self.tg_headers())
        self.refresh_csrf()
        data = self.create_order(self.sell_payload())
        self.app.config["BOT_USERNAME"] = ""
        html = self.client.get(f"/order/{data['token']}").get_data(as_text=True)
        self.assertIn("Скопировать ссылку", html)
        self.assertNotIn('id="orderLink"', html)
        self.assertIn('data-copy="http://localhost/order/' + data["token"] + '"', html)


class AdminPricingSettingsTest(AppTestCase):
    def test_admin_pricing_controls_and_save(self):
        self.login_admin()
        page = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertIn('id="pricing"', page)
        self.assertIn('data-step-target="#fee_percent"', page)
        self.assertIn('data-step-target="#min_order_usd"', page)
        self.assertIn('data-step-target="#max_order_usd"', page)
        self.assertIn('id="fee_percent" name="fee_percent"', page)

        res = self.post_form("/admin/settings/pricing", {
            "fee_percent": "8.5", "min_order_usd": "50", "max_order_usd": "5000",
        })
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["Location"].endswith("#pricing"))

        page = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertIn("8,5%", page)
        self.assertIn("$50 – $5000", page)
        self.assertIn("задано в админке", page)

        terms = self.client.get("/terms").get_data(as_text=True)
        self.assertIn("$50", terms)
        self.assertIn("$5000", terms)

        data = self.client.get("/api/rates").get_json()["rates"]
        self.assertEqual(data["fee_percent"], "8.5")
        self.assertEqual(data["limits"], {"min_usd": "50", "max_usd": "5000"})

        below = self.post_json("/api/quote", {"direction": "sell", "asset": "USDT", "fiat": "RUB", "amount": "10"}, expect=422)
        self.assertEqual(below.get_json()["error"]["code"], "amount_below_min")
        quote = self.post_json("/api/quote", {"direction": "sell", "asset": "USDT", "fiat": "RUB", "amount": "100"}, expect=200)
        self.assertEqual(quote.get_json()["quote"]["fee_percent"], "8.5")
        # База 1 USDT = 90 ₽, спред 8.5% → курс продажи 90 × (1 − 0.085) = 82.35
        self.assertEqual(quote.get_json()["quote"]["customer_rate"], "82.35")

        self.refresh_csrf()
        order = self.create_order(self.sell_payload(amount="100"))
        row = self.order_row(order["token"])
        self.assertEqual(row["fee_percent"], "8.5")

    def test_admin_pricing_validation_and_reset(self):
        self.login_admin()
        res = self.post_form("/admin/settings/pricing", {
            "fee_percent": "60", "min_order_usd": "100", "max_order_usd": "50",
        })
        self.assertEqual(res.status_code, 302)
        page = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertIn("Настройки не сохранены", page)
        self.assertEqual(runtime_settings.get_fee_percent(), config.FEE_PERCENT)
        self.assertEqual(runtime_settings.get_min_order_usd(), config.MIN_ORDER_USD)
        self.assertEqual(runtime_settings.get_max_order_usd(), config.MAX_ORDER_USD)

        self.post_form("/admin/settings/pricing", {
            "fee_percent": "7,5", "min_order_usd": "30", "max_order_usd": "3000",
        })
        self.assertEqual(runtime_settings.get_fee_percent(), Decimal("7.5"))
        self.assertEqual(runtime_settings.get_min_order_usd(), Decimal("30"))
        self.assertEqual(runtime_settings.get_max_order_usd(), Decimal("3000"))

        res = self.post_form("/admin/settings/pricing/reset", {})
        self.assertEqual(res.status_code, 302)
        self.assertEqual(runtime_settings.get_fee_percent(), config.FEE_PERCENT)
        self.assertEqual(runtime_settings.get_min_order_usd(), config.MIN_ORDER_USD)
        self.assertEqual(runtime_settings.get_max_order_usd(), config.MAX_ORDER_USD)
        page = self.client.get("/admin/settings").get_data(as_text=True)
        self.assertNotIn("задано в админке", page)


if __name__ == "__main__":
    unittest.main()
