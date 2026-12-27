# -*- coding: utf-8 -*-
"""Тесты проверки Telegram initData, CSRF и вспомогательных функций безопасности."""

import json
import time
import unittest
from urllib.parse import parse_qsl

from flask import Flask, session

import security
from security import (
    TelegramAuthError, get_csrf_token, login_rate_limited, record_login_failure,
    reset_login_failures, safe_next_url, validate_csrf, verify_telegram_init_data,
)

try:
    from .helpers import sign_init_data
except ImportError:
    from helpers import sign_init_data

BOT_TOKEN = "123456:TEST-BOT-TOKEN"


def user_json(**extra):
    user = {"id": 777001, "first_name": "Иван", "username": "ivan_test", "language_code": "ru"}
    user.update(extra)
    return user


class TelegramInitDataTest(unittest.TestCase):
    def test_valid(self):
        init_data = sign_init_data(user_json(), BOT_TOKEN, start_param="ord_abc", query_id="Q1")
        payload = verify_telegram_init_data(init_data, BOT_TOKEN)
        self.assertEqual(payload["user"]["id"], 777001)
        self.assertEqual(payload["user"]["username"], "ivan_test")
        self.assertEqual(payload["start_param"], "ord_abc")
        self.assertEqual(payload["query_id"], "Q1")
        self.assertGreater(payload["auth_date"], 0)

    def test_no_start_param(self):
        payload = verify_telegram_init_data(sign_init_data(user_json(), BOT_TOKEN), BOT_TOKEN)
        self.assertEqual(payload["start_param"], "")

    def test_tampered_fields(self):
        init_data = sign_init_data(user_json(), BOT_TOKEN)
        pairs = dict(parse_qsl(init_data))
        pairs["user"] = json.dumps(user_json(id=1), ensure_ascii=False)
        tampered = "&".join(f"{k}={v}" for k, v in pairs.items())
        # Значения не URL-кодируем повторно: подпись всё равно должна не сойтись.
        with self.assertRaises(TelegramAuthError) as ctx:
            verify_telegram_init_data(tampered, BOT_TOKEN)
        self.assertIn("недействительна", str(ctx.exception))

    def test_modified_auth_date(self):
        init_data = sign_init_data(user_json(), BOT_TOKEN, auth_date=int(time.time()) - 10)
        tampered = init_data.replace("auth_date=", "auth_date=9")
        with self.assertRaises(TelegramAuthError):
            verify_telegram_init_data(tampered, BOT_TOKEN)

    def test_wrong_bot_token(self):
        init_data = sign_init_data(user_json(), BOT_TOKEN)
        with self.assertRaises(TelegramAuthError):
            verify_telegram_init_data(init_data, "999:OTHER-TOKEN")

    def test_expired_and_future(self):
        old = sign_init_data(user_json(), BOT_TOKEN, auth_date=1000000)
        with self.assertRaises(TelegramAuthError) as ctx:
            verify_telegram_init_data(old, BOT_TOKEN)
        self.assertIn("устарела", str(ctx.exception))
        # Явный now: ровно через сутки после auth_date — ещё свежее окно.
        payload = verify_telegram_init_data(old, BOT_TOKEN, now=1000000 + 86400)
        self.assertEqual(payload["user"]["id"], 777001)
        with self.assertRaises(TelegramAuthError):
            verify_telegram_init_data(old, BOT_TOKEN, now=1000000 + 86401)

        future = sign_init_data(user_json(), BOT_TOKEN, auth_date=int(time.time()) + 600)
        with self.assertRaises(TelegramAuthError) as ctx:
            verify_telegram_init_data(future, BOT_TOKEN)
        self.assertIn("время", str(ctx.exception))

    def test_max_age_argument(self):
        init_data = sign_init_data(user_json(), BOT_TOKEN, auth_date=1000000)
        with self.assertRaises(TelegramAuthError):
            verify_telegram_init_data(init_data, BOT_TOKEN, max_age=86400)
        payload = verify_telegram_init_data(init_data, BOT_TOKEN, max_age=10 ** 12)
        self.assertEqual(payload["auth_date"], 1000000)

    def test_missing_or_broken(self):
        for init_data, bot_token in (("", BOT_TOKEN), ("user=%7B%7D&hash=abc", ""), ("", "")):
            with self.assertRaises(TelegramAuthError):
                verify_telegram_init_data(init_data, bot_token)
        # Нет hash
        with self.assertRaises(TelegramAuthError) as ctx:
            verify_telegram_init_data("auth_date=1&user=%7B%7D", BOT_TOKEN)
        self.assertIn("подпись", str(ctx.exception).lower())

    def test_broken_json_or_missing_user(self):
        # Подписываем заведомо плохой user — подпись верна, но пользователя нет.
        fields = {"auth_date": str(int(time.time())), "user": "not-json"}
        import hashlib
        import hmac
        data_check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        signature = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        init_data = f"auth_date={fields['auth_date']}&user=not-json&hash={signature}"
        with self.assertRaises(TelegramAuthError) as ctx:
            verify_telegram_init_data(init_data, BOT_TOKEN)
        self.assertIn("пользователя", str(ctx.exception))

        # Пустой объект пользователя (без id).
        init_data = sign_init_data({}, BOT_TOKEN)
        with self.assertRaises(TelegramAuthError):
            verify_telegram_init_data(init_data, BOT_TOKEN)

    def test_query_id_is_part_of_signature(self):
        init_data = sign_init_data(user_json(), BOT_TOKEN, query_id="AAA")
        # Меняем query_id, подпись ломается.
        with self.assertRaises(TelegramAuthError):
            verify_telegram_init_data(init_data.replace("query_id=AAA", "query_id=BBB"), BOT_TOKEN)


class CsrfAndHelpersTest(unittest.TestCase):
    def test_csrf_roundtrip(self):
        app = Flask(__name__)
        app.secret_key = "test"
        with app.test_request_context("/"):
            token = get_csrf_token()
            self.assertTrue(token)
            self.assertEqual(token, get_csrf_token())
            self.assertTrue(validate_csrf(token))
            self.assertFalse(validate_csrf("wrong"))
            self.assertFalse(validate_csrf(""))
            self.assertFalse(validate_csrf(None))

    def test_csrf_cannot_validate_without_session_token(self):
        app = Flask(__name__)
        app.secret_key = "test"
        with app.test_request_context("/"):
            self.assertFalse(validate_csrf("some-token"))

    def test_safe_next_url(self):
        self.assertEqual(safe_next_url("/admin/orders/5?x=1"), "/admin/orders/5?x=1")
        self.assertEqual(safe_next_url("/admin"), "/admin")
        for bad in ("", None, "https://evil.example/admin", "//evil.example", "/\\evil.example",
                    "evil", "javascript:alert(1)", "http://localhost/admin"):
            with self.subTest(bad=bad):
                self.assertEqual(safe_next_url(bad), "")

    def test_login_rate_limit(self):
        key = "test-limit-key-1"
        reset_login_failures(key)
        for _ in range(7):
            self.assertFalse(login_rate_limited(key, limit=8, window=600))
            record_login_failure(key, window=600)
        self.assertFalse(login_rate_limited(key, limit=8, window=600))
        record_login_failure(key, window=600)
        self.assertTrue(login_rate_limited(key, limit=8, window=600))
        reset_login_failures(key)
        self.assertFalse(login_rate_limited(key, limit=8, window=600))

    def test_login_rate_limit_window_expires(self):
        key = "test-limit-key-2"
        reset_login_failures(key)
        security._login_attempts[key] = [time.time() - 601] * 10
        self.assertFalse(login_rate_limited(key, limit=8, window=600))

    def test_action_rate_limit(self):
        key = "test-action-key"
        reset_login_failures(key)
        self.assertFalse(security.action_rate_limited(key, limit=3, window=60))
        self.assertFalse(security.action_rate_limited(key, limit=3, window=60))
        self.assertFalse(security.action_rate_limited(key, limit=3, window=60))
        self.assertTrue(security.action_rate_limited(key, limit=3, window=60))
        reset_login_failures(key)
        self.assertFalse(security.action_rate_limited(key, limit=3, window=60))

    def test_attempts_dict_is_pruned(self):
        saved = dict(security._login_attempts)
        try:
            security._login_attempts.clear()
            now = time.time()
            for i in range(security._ATTEMPTS_MAX_KEYS + 50):
                security._login_attempts[f"old-{i}"] = [now - 3600]
            security._login_attempts["fresh"] = [now]
            self.assertFalse(security.action_rate_limited("fresh-check", limit=5, window=60))
            self.assertLessEqual(len(security._login_attempts), security._ATTEMPTS_MAX_KEYS + 2)
            self.assertIn("fresh", security._login_attempts)
        finally:
            security._login_attempts.clear()
            security._login_attempts.update(saved)


if __name__ == "__main__":
    unittest.main()
