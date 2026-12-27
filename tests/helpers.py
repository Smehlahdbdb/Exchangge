# -*- coding: utf-8 -*-
"""Общие помощники тестов ShadowEchange."""

import hashlib
import hmac
import json
import re
import time
from urllib.parse import urlencode

import rates

USDT_TRC20_WALLET = "T" + "A" * 33
USDT_TON_WALLET = "UQ" + "A" * 46
BTC_WALLET = "bc1q" + "a" * 38
ETH_WALLET = "0x" + "a" * 40
SOL_WALLET = "A" * 32
XMR_WALLET = "4A" + "A" * 93
ZEC_WALLET = "t1" + "a" * 33
LTC_WALLET = "L" + "A" * 32

FIXTURE_FIATS = {
    "RUB": "90", "KZT": "450", "BYN": "3", "UAH": "45", "UZS": "12000",
    "KGS": "87", "TJS": "9", "TMT": "3.5", "AZN": "1.7", "AMD": "360",
    "GEL": "2.6", "MDL": "18",
}
FIXTURE_CRYPTO = {
    "USDT": "1", "BTC": "40000", "ETH": "2000", "GRAM": "0.7", "TRX": "0.28",
    "SOL": "140", "BNB": "600", "XMR": "160", "ZEC": "40", "LTC": "80",
}


def fixture_snapshot(source="google", via="test"):
    return rates.snapshot_from_rates(FIXTURE_FIATS, FIXTURE_CRYPTO, source=source, via=via)


def csrf_from_html(html):
    match = re.search(r'<meta name="csrf-token" content="([^"]+)"', html)
    if not match:
        raise AssertionError("В HTML нет meta csrf-token")
    return match.group(1)


def sign_init_data(user, bot_token, auth_date=None, **extra):
    fields = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user, ensure_ascii=False, separators=(",", ":")),
    }
    fields.update({key: str(value) for key, value in extra.items()})
    data_check = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    signature = hmac.new(secret, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode({**fields, "hash": signature})


def admin_login(client, login="admin", password="test-admin-pass"):
    page = client.get("/admin/login")
    token = csrf_from_html(page.get_data(as_text=True))
    return client.post(
        "/admin/login",
        data={"csrf_token": token, "login": login, "password": password},
        follow_redirects=False,
    )
