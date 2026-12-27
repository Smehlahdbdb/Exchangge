# -*- coding: utf-8 -*-
"""Тесты расчёта курсов, маржи и лимитов."""

import unittest
from decimal import Decimal

from pricing import PricingError, build_rates_payload, calculate_quote, format_amount, format_fee_percent, format_rate

try:
    from .helpers import fixture_snapshot
except ImportError:
    from helpers import fixture_snapshot


class PricingTest(unittest.TestCase):
    def setUp(self):
        self.snap = fixture_snapshot()

    def test_sell_usdt_rub_formula(self):
        q = calculate_quote("sell", "USDT", "RUB", "100", self.snap)
        self.assertEqual(q["google_rate"], "90")
        self.assertEqual(q["customer_rate"], "85.5")
        self.assertEqual(q["amount_send"], "100")
        self.assertEqual(q["amount_receive"], "8550")
        self.assertEqual(q["fee_value_fiat"], "450")
        self.assertEqual(q["google_value_fiat"], "9000")
        self.assertEqual(q["usd_volume"], "100")
        self.assertEqual(q["send_code"], "USDT")
        self.assertEqual(q["receive_code"], "RUB")
        self.assertEqual(q["fee_percent_label"], "5")

    def test_buy_usdt_rub_formula(self):
        q = calculate_quote("buy", "USDT", "RUB", "8550", self.snap)
        self.assertEqual(q["google_rate"], "90")
        self.assertEqual(q["customer_rate"], "94.736842")
        self.assertEqual(q["amount_send"], "8550")
        self.assertEqual(q["amount_receive"], "90.25")
        self.assertEqual(q["send_code"], "RUB")
        self.assertEqual(q["receive_code"], "USDT")

    def test_buy_gives_95_percent_of_google_crypto_amount(self):
        q = calculate_quote("buy", "USDT", "RUB", "9000", self.snap)
        self.assertAlmostEqual(float(q["amount_receive"]), 100 * 0.95, places=4)
        self.assertAlmostEqual(float(q["customer_rate"]), 90 / 0.95, places=5)

    def test_btc_sell_and_buy(self):
        sell = calculate_quote("sell", "BTC", "RUB", "0.5", self.snap)
        self.assertEqual(sell["google_rate"], "3600000")
        self.assertEqual(sell["customer_rate"], "3420000")
        self.assertEqual(sell["amount_receive"], "1710000")
        self.assertEqual(sell["usd_volume"], "20000")

        buy = calculate_quote("buy", "BTC", "RUB", "3600000", self.snap)
        self.assertEqual(buy["amount_receive"], "0.95")
        self.assertEqual(buy["usd_volume"], "40000")

    def test_swap_usdt_btc(self):
        q = calculate_quote("swap", "USDT", "", "40000", self.snap, receive_asset="BTC")
        self.assertEqual(q["direction"], "swap")
        self.assertEqual(q["receive_asset"], "BTC")
        self.assertEqual(q["send_code"], "USDT")
        self.assertEqual(q["receive_code"], "BTC")
        self.assertEqual(q["amount_send"], "40000")
        self.assertEqual(q["amount_receive"], "0.95")
        self.assertEqual(q["usd_volume"], "40000")

    def test_crypto_is_rounded_down_for_client_buy(self):
        q = calculate_quote("buy", "USDT", "RUB", "2500", self.snap)
        self.assertEqual(q["amount_receive"], "26.388888")

    def test_limits_buy_rub(self):
        with self.assertRaises(PricingError) as ctx:
            calculate_quote("buy", "USDT", "RUB", "1799.99", self.snap)
        self.assertEqual(ctx.exception.code, "amount_below_min")
        ok_min = calculate_quote("buy", "USDT", "RUB", "1800", self.snap)
        self.assertEqual(ok_min["usd_volume"], "20")
        ok_max = calculate_quote("buy", "USDT", "RUB", "4500000", self.snap)
        self.assertEqual(ok_max["usd_volume"], "50000")
        with self.assertRaises(PricingError) as ctx:
            calculate_quote("buy", "USDT", "RUB", "4500000.01", self.snap)
        self.assertEqual(ctx.exception.code, "amount_above_max")

    def test_limits_sell_usdt(self):
        with self.assertRaises(PricingError) as ctx:
            calculate_quote("sell", "USDT", "RUB", "19.99", self.snap)
        self.assertEqual(ctx.exception.code, "amount_below_min")
        ok = calculate_quote("sell", "USDT", "RUB", "20", self.snap)
        self.assertEqual(ok["usd_volume"], "20")
        ok = calculate_quote("sell", "USDT", "RUB", "50000", self.snap)
        self.assertEqual(ok["usd_volume"], "50000")
        with self.assertRaises(PricingError) as ctx:
            calculate_quote("sell", "USDT", "RUB", "50000.01", self.snap)
        self.assertEqual(ctx.exception.code, "amount_above_max")

    def test_limits_btc_minimum_rounding(self):
        ok = calculate_quote("sell", "BTC", "RUB", "0.0005", self.snap)
        self.assertEqual(ok["amount_send"], "0.0005")
        with self.assertRaises(PricingError) as ctx:
            calculate_quote("sell", "BTC", "RUB", "0.00049", self.snap)
        self.assertEqual(ctx.exception.code, "amount_below_min")

    def test_invalid_inputs(self):
        cases = [
            (("hold", "USDT", "RUB", "100"), "invalid_direction", "direction"),
            (("sell", "DOGE", "RUB", "100"), "invalid_asset", "asset"),
            (("sell", "USDT", "USD", "100"), "invalid_fiat", "fiat"),
            (("sell", "USDT", "RUB", "0"), "amount_required", "amount"),
            (("sell", "USDT", "RUB", "-10"), "amount_required", "amount"),
            (("sell", "USDT", "RUB", ""), "amount_required", "amount"),
            (("sell", "USDT", "RUB", "abc"), "invalid_amount", "amount"),
            (("buy", "USDT", "RUB", "abc"), "invalid_amount", "amount"),
        ]
        for args, code, field in cases:
            with self.subTest(args=args):
                with self.assertRaises(PricingError) as ctx:
                    calculate_quote(*args, self.snap)
                self.assertEqual(ctx.exception.code, code)
                self.assertEqual(ctx.exception.field, field)
        with self.assertRaises(PricingError) as ctx:
            calculate_quote("swap", "USDT", "", "100", self.snap, receive_asset="USDT")
        self.assertEqual(ctx.exception.code, "same_asset")

    def test_decimal_comma_and_spaces(self):
        q = calculate_quote("sell", "USDT", "RUB", "1 000,5", self.snap)
        self.assertEqual(q["amount_send"], "1000.5")
        self.assertEqual(q["amount_receive"], "85542.75")

    def test_invalid_fee(self):
        with self.assertRaises(PricingError) as ctx:
            calculate_quote("sell", "USDT", "RUB", "100", self.snap, fee_percent="51")
        self.assertEqual(ctx.exception.code, "invalid_fee")

    def test_zero_fee_gives_google_rate(self):
        q = calculate_quote("sell", "USDT", "RUB", "100", self.snap, fee_percent="0")
        self.assertEqual(q["customer_rate"], q["google_rate"])
        q = calculate_quote("buy", "USDT", "RUB", "9000", self.snap, fee_percent="0")
        self.assertEqual(q["customer_rate"], q["google_rate"])
        self.assertEqual(q["amount_receive"], "100")

    def test_missing_pair_or_rates(self):
        broken = {"crypto": {}, "fiat": {}}
        with self.assertRaises(PricingError) as ctx:
            calculate_quote("sell", "USDT", "RUB", "100", broken)
        self.assertEqual(ctx.exception.code, "rate_unavailable")

    def test_rates_payload(self):
        payload = build_rates_payload(self.snap)
        pair = payload["pairs"]["USDT"]["RUB"]
        self.assertEqual(pair["google_rate"], "90")
        self.assertEqual(pair["sell_rate"], "85.5")
        self.assertEqual(pair["buy_rate"], "94.736842")
        self.assertEqual(payload["swaps"]["USDT"]["BTC"]["swap_rate"], "0.000024")
        btc = payload["pairs"]["BTC"]["KZT"]
        self.assertEqual(btc["google_rate"], "18000000")
        self.assertEqual(btc["sell_rate"], "17100000")
        self.assertTrue(payload["source"]["all_google"])
        self.assertEqual(payload["source"]["google_count"], 22)
        self.assertEqual(payload["limits"], {"min_usd": "20", "max_usd": "50000"})
        self.assertEqual(payload["fee_percent"], "5")
        self.assertEqual(payload["fee_percent_label"], "5")
        self.assertEqual(len(payload["pairs"]["USDT"]), 12)

    def test_rates_payload_metadata_matches_each_code(self):
        from constants import CRYPTO, FIATS
        payload = build_rates_payload(self.snap)
        self.assertEqual(set(payload["crypto"]), set(CRYPTO))
        for asset, meta in payload["crypto"].items():
            with self.subTest(asset=asset):
                self.assertEqual(meta["name"], CRYPTO[asset]["name"])
                self.assertEqual([n["code"] for n in meta["networks"]], CRYPTO[asset]["networks"])
        self.assertEqual(set(payload["fiats"]), set(FIATS))
        self.assertEqual([n["code"] for n in payload["crypto"]["USDT"]["networks"]], ["TRC20", "TON", "ERC20", "BEP20"])

    def test_formatting_helpers(self):
        self.assertEqual(format_fee_percent(Decimal("5")), "5")
        self.assertEqual(format_fee_percent(Decimal("12.5000")), "12,5")
        self.assertEqual(format_amount("8550", "RUB").replace("\u00a0", " "), "8 550 ₽")
        self.assertEqual(format_amount("100", "USDT", trim=True), "100 USDT")
        self.assertEqual(format_rate("85.5", "USDT", "RUB").replace("\u00a0", " "), "1 USDT = 85,50 ₽")
        self.assertEqual(format_rate("0.000024", "USDT", "BTC").replace("\u00a0", " "), "1 USDT = 0,000024 BTC")


if __name__ == "__main__":
    unittest.main()
