# -*- coding: utf-8 -*-
"""Тесты парсеров курсов, свежести котировок, снимка и сервиса курсов."""

import json
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

import rates
from rates import (
    FallbackRatesClient, GoogleFinanceClient, GoogleQuote, RateService, RateSourceError,
    StaticRateService, build_snapshot, snapshot_from_rates, validate_google_quote,
)

try:
    from .helpers import FIXTURE_CRYPTO, FIXTURE_FIATS
except ImportError:
    from helpers import FIXTURE_CRYPTO, FIXTURE_FIATS


class FakeResponse:
    def __init__(self, status_code=200, text="", data=None):
        self.status_code = status_code
        self.text = text
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


class ParseNumberTest(unittest.TestCase):
    def test_valid_formats(self):
        cases = {
            "82.5042": "82.5042",
            "82,5042": "82.5042",
            "45,361.89": "45361.89",
            "1,234,567": "1234567",
            "1 000,5": "1000.5",
            "1\u00a0000,50": "1000.50",
            "$45,361.89": "45361.89",
            "0.717874": "0.717874",
            "  45394  ": "45394",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(rates._parse_number(raw), Decimal(expected))
        self.assertEqual(rates._parse_number(12.5), Decimal("12.5"))
        self.assertEqual(rates._parse_number(7), Decimal("7"))

    def test_invalid_formats(self):
        for raw in ("", "   ", "abc", None):
            with self.subTest(raw=raw):
                with self.assertRaises(RateSourceError):
                    rates._parse_number(raw)


class JinaParserTest(unittest.TestCase):
    NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)

    def test_today_quote(self):
        text = "Title: USD/RUB\n\nMarkdown Content:\n# USD/RUB\n82.5042\nToday\n+0.35 (0.43%)"
        quote = GoogleFinanceClient.parse_jina_markdown(text, now=self.NOW)
        self.assertEqual(quote.price, Decimal("82.5042"))
        self.assertEqual(quote.quoted_at, self.NOW)
        self.assertEqual(quote.via, "jina")
        self.assertEqual(validate_google_quote("USD-RUB", quote, now=self.NOW), Decimal("82.5042"))

    def test_dated_quote_this_year(self):
        text = (
            "Markdown Content:\n# BTC-USD\n45,361.89\n"
            "Dec 22, 9:15:30 AM UTC\n"
        )
        quote = GoogleFinanceClient.parse_jina_markdown(text, now=self.NOW)
        self.assertEqual(quote.price, Decimal("45361.89"))
        self.assertEqual(quote.quoted_at, datetime(2026, 12, 22, 9, 15, 30, tzinfo=timezone.utc))

    def test_pm_and_new_year_rollover(self):
        now = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
        text = "Markdown Content:\n# TON-USD\n0.72\nDec 31, 11:59:00 PM UTC"
        quote = GoogleFinanceClient.parse_jina_markdown(text, now=now)
        self.assertEqual(quote.quoted_at, datetime(2025, 12, 31, 23, 59, tzinfo=timezone.utc))
        # 2 дня — ещё свежая для крипты.
        self.assertEqual(validate_google_quote("TON-USD", quote, now=now), Decimal("0.72"))

    def test_missing_marker_or_quote(self):
        with self.assertRaises(RateSourceError):
            GoogleFinanceClient.parse_jina_markdown("no marker here", now=self.NOW)
        with self.assertRaises(RateSourceError):
            GoogleFinanceClient.parse_jina_markdown("Markdown Content:\nWe couldn't find this page", now=self.NOW)
        with self.assertRaises(RateSourceError):
            GoogleFinanceClient.parse_jina_markdown("Markdown Content:\n# TON-USD\n0\nToday", now=self.NOW)

    def test_no_date_means_unknown_freshness(self):
        quote = GoogleFinanceClient.parse_jina_markdown("Markdown Content:\n# TRX-USD\n0.2787\n", now=self.NOW)
        self.assertEqual(quote.price, Decimal("0.2787"))
        self.assertIsNone(quote.quoted_at)
        self.assertEqual(validate_google_quote("TRX-USD", quote, now=self.NOW), Decimal("0.2787"))


class GoogleFreshnessTest(unittest.TestCase):
    NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)

    def test_crypto_max_72h(self):
        fresh = GoogleQuote(Decimal("45394"), self.NOW - timedelta(hours=71))
        self.assertEqual(validate_google_quote("BTC-USD", fresh, now=self.NOW), Decimal("45394"))
        stale = GoogleQuote(Decimal("0.72"), self.NOW - timedelta(hours=73))
        with self.assertRaises(RateSourceError) as ctx:
            validate_google_quote("TON-USD", stale, now=self.NOW)
        self.assertIn("Устаревшая", str(ctx.exception))

    def test_fiat_max_10_days(self):
        fresh = GoogleQuote(Decimal("82.5"), self.NOW - timedelta(days=9))
        self.assertEqual(validate_google_quote("USD-RUB", fresh, now=self.NOW), Decimal("82.5"))
        stale = GoogleQuote(Decimal("82.5"), self.NOW - timedelta(days=11))
        with self.assertRaises(RateSourceError):
            validate_google_quote("USD-RUB", stale, now=self.NOW)

    def test_zero_or_missing_quote(self):
        for quote in (None, GoogleQuote(Decimal("0")), GoogleQuote(Decimal("-1"))):
            with self.assertRaises(RateSourceError):
                validate_google_quote("USD-RUB", quote, now=self.NOW)


class SnapshotTest(unittest.TestCase):
    def test_all_google(self):
        snap = snapshot_from_rates(FIXTURE_FIATS, FIXTURE_CRYPTO)
        src = snap["source"]
        self.assertEqual(src["label"], "Google Finance")
        self.assertTrue(src["all_google"])
        self.assertTrue(src["google_used"])
        self.assertEqual(src["google_count"], 22)
        self.assertEqual(src["total_count"], 22)
        self.assertEqual(src["fiat_other"], [])
        self.assertEqual(src["crypto_other"], [])
        self.assertEqual(src["google_via"], "Google Finance")
        self.assertIn("Все котировки", src["note"])
        self.assertEqual(snap["fiat"]["RUB"]["per_usd"], "90")
        self.assertEqual(snap["crypto"]["USDT"]["usd"], "1")

    def test_mixed_sources(self):
        fiat_values = {code: {"value": Decimal(v), "source": "google", "via": "direct"}
                       for code, v in FIXTURE_FIATS.items()}
        del fiat_values["MDL"]
        fiat_values["GEL"] = {"value": Decimal("2.6"), "source": "fallback", "via": "open.er-api.com"}
        crypto_values = {asset: {"value": Decimal(v), "source": "google", "via": "direct"}
                         for asset, v in FIXTURE_CRYPTO.items()}
        crypto_values["USDT"] = {"value": Decimal("1"), "source": "fallback", "via": "CoinGecko"}
        snap = build_snapshot(fiat_values, crypto_values, mode="jina")
        src = snap["source"]
        self.assertEqual(src["label"], "Google Finance + резерв")
        self.assertFalse(src["all_google"])
        self.assertTrue(src["google_used"])
        self.assertEqual(src["google_count"], 19)
        self.assertEqual(src["fiat_google"], ["RUB", "KZT", "BYN", "UAH", "UZS", "KGS", "TJS", "TMT", "AZN", "AMD"])
        self.assertEqual(set(src["fiat_other"]), {"GEL", "MDL"})
        self.assertEqual(src["crypto_google"], ["BTC", "ETH", "GRAM", "TRX", "SOL", "BNB", "XMR", "ZEC", "LTC"])
        self.assertEqual(src["crypto_other"], ["USDT"])
        self.assertEqual(src["google_via"], "Google Finance (Jina Reader)")
        self.assertEqual(snap["fiat"]["MDL"]["source"], "emergency")
        self.assertEqual(snap["fiat"]["GEL"]["source"], "fallback")
        self.assertEqual(snap["crypto"]["USDT"]["source"], "fallback")

    def test_fallback_only(self):
        fiat_values = {code: {"value": Decimal(v), "source": "fallback", "via": "open.er-api.com"}
                       for code, v in FIXTURE_FIATS.items()}
        crypto_values = {asset: {"value": Decimal(v), "source": "fallback", "via": "CoinGecko"}
                         for asset, v in FIXTURE_CRYPTO.items()}
        snap = build_snapshot(fiat_values, crypto_values, mode="fallback")
        src = snap["source"]
        self.assertEqual(src["label"], "Резервный источник")
        self.assertFalse(src["all_google"])
        self.assertFalse(src["google_used"])
        self.assertEqual(src["google_count"], 0)


class GoogleClientTest(unittest.TestCase):
    def test_direct_parse(self):
        html = (
            '<div data-last-price="82.5042" data-last-normal-market-timestamp="1766400000">'
            "USD/RUB</div>"
        )
        client = GoogleFinanceClient(timeout=1)
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, html)) as get:
            quote = client.quote_direct("USD-RUB")
        self.assertEqual(quote.price, Decimal("82.5042"))
        self.assertEqual(quote.via, "direct")
        self.assertEqual(quote.quoted_at, datetime.fromtimestamp(1766400000, tz=timezone.utc))
        self.assertIn("USD-RUB", get.call_args[0][0])

    def test_direct_verification_page_and_errors(self):
        client = GoogleFinanceClient(timeout=1)
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "<html>Verifying…</html>")):
            with self.assertRaises(RateSourceError):
                client.quote_direct("USD-RUB")
        with mock.patch("rates.requests.get", return_value=FakeResponse(500, "")):
            with self.assertRaises(RateSourceError):
                client.quote_direct("USD-RUB")
        with mock.patch("rates.requests.get", side_effect=rates.requests.ConnectionError("down")):
            with self.assertRaises(RateSourceError):
                client.quote_direct("USD-RUB")
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "<html>no price</html>")):
            with self.assertRaises(RateSourceError):
                client.quote_direct("USD-RUB")

    def test_serpapi_parse(self):
        payload = {"summary": {"extracted_price": 45361.89, "timestamp": 1766400000}}
        client = GoogleFinanceClient(timeout=1, serpapi_key="key")
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "", payload)) as get:
            quote = client.quote_serpapi("BTC-USD")
        self.assertEqual(quote.price, Decimal("45361.89"))
        self.assertEqual(quote.via, "serpapi")
        params = get.call_args[1]["params"]
        self.assertEqual(params["engine"], "google_finance")
        self.assertEqual(params["q"], "BTC-USD")
        self.assertEqual(params["api_key"], "key")

    def test_serpapi_error(self):
        client = GoogleFinanceClient(timeout=1, serpapi_key="key")
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "", {"error": "Invalid API key"})):
            with self.assertRaises(RateSourceError) as ctx:
                client.quote_serpapi("BTC-USD")
        self.assertIn("Invalid API key", str(ctx.exception))
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "", {"summary": {}})):
            with self.assertRaises(RateSourceError):
                client.quote_serpapi("BTC-USD")

    def test_choose_mode(self):
        serp = GoogleFinanceClient(serpapi_key="key")
        self.assertEqual(serp.choose_mode(), "serpapi")

        direct_ok = GoogleFinanceClient()
        with mock.patch.object(direct_ok, "quote_direct", return_value=GoogleQuote(Decimal("82.5"))):
            self.assertEqual(direct_ok.choose_mode(), "direct")

        direct_fails = GoogleFinanceClient(direct_enabled=True, jina_enabled=True)
        with mock.patch.object(direct_fails, "quote_direct", side_effect=RateSourceError("blocked")):
            self.assertEqual(direct_fails.choose_mode(), "jina")

        disabled = GoogleFinanceClient(direct_enabled=False, jina_enabled=False)
        with self.assertRaises(RateSourceError):
            disabled.choose_mode()

    def test_fetch_quotes_collects_partial_errors(self):
        client = GoogleFinanceClient()
        good = GoogleQuote(Decimal("82.5"), via="direct")

        def fake_quote(pair, mode):
            if pair == "USD-RUB":
                return good
            raise RateSourceError("нет пары")

        with mock.patch.object(client, "choose_mode", return_value="direct"), \
                mock.patch.object(client, "quote", side_effect=fake_quote):
            quotes, errors, mode = client.fetch_quotes(["USD-RUB", "USDT-USD"])
        self.assertEqual(mode, "direct")
        self.assertEqual(quotes, {"USD-RUB": good})
        self.assertIn("USDT-USD", errors)


class FallbackClientTest(unittest.TestCase):
    def test_fetch_fiat_ok(self):
        data = {"result": "success", "rates": {"RUB": 82.5, "KZT": 463.2, "USD": 1}}
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "", data)):
            result = FallbackRatesClient(timeout=1).fetch_fiat()
        self.assertEqual(result["RUB"], {"value": Decimal("82.5"), "source": "fallback", "via": "open.er-api.com"})
        self.assertIn("KZT", result)
        self.assertNotIn("USD", result)
        self.assertNotIn("GEL", result)  # отсутствующая валюта пропускается

    def test_fetch_fiat_errors(self):
        client = FallbackRatesClient(timeout=1)
        with mock.patch("rates.requests.get", return_value=FakeResponse(500, "")):
            with self.assertRaises(RateSourceError):
                client.fetch_fiat()
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "", {"result": "error"})):
            with self.assertRaises(RateSourceError):
                client.fetch_fiat()
        with mock.patch("rates.requests.get", side_effect=rates.requests.Timeout("t")):
            with self.assertRaises(RateSourceError):
                client.fetch_fiat()
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "", {"result": "success", "rates": {}})):
            with self.assertRaises(RateSourceError):
                client.fetch_fiat()

    def test_fetch_crypto_ok(self):
        data = {
            "tether": {"usd": 0.9993}, "bitcoin": {"usd": 45394}, "ethereum": {"usd": 1475.68},
            "the-open-network": {"usd": 0.717874}, "tron": {"usd": 0.278802},
        }
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "", data)) as get:
            result = FallbackRatesClient(timeout=1).fetch_crypto()
        self.assertEqual(result["USDT"]["value"], Decimal("0.9993"))
        self.assertEqual(result["BTC"]["value"], Decimal("45394"))
        self.assertEqual(result["GRAM"]["via"], "CoinGecko")
        self.assertEqual(result["GRAM"]["source"], "fallback")
        self.assertEqual(get.call_args[1]["params"]["vs_currencies"], "usd")

    def test_fetch_crypto_errors(self):
        client = FallbackRatesClient(timeout=1)
        with mock.patch("rates.requests.get", return_value=FakeResponse(429, "")):
            with self.assertRaises(RateSourceError):
                client.fetch_crypto()
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, "", {"bitcoin": {"usd": 0}})):
            with self.assertRaises(RateSourceError):
                client.fetch_crypto()

    def test_disabled(self):
        client = FallbackRatesClient(timeout=1, enabled=False)
        with self.assertRaises(RateSourceError):
            client.fetch_fiat()
        with self.assertRaises(RateSourceError):
            client.fetch_crypto()


class FakeGoogleClient:
    def __init__(self, quotes_by_pair, mode="direct"):
        self.quotes = quotes_by_pair
        self.mode = mode
        self.calls = 0

    def fetch_quotes(self, pairs):
        self.calls += 1
        quotes, errors = {}, {}
        for pair in pairs:
            if pair in self.quotes:
                quotes[pair] = self.quotes[pair]
            else:
                errors[pair] = "нет данных"
        return quotes, errors, self.mode


class FakeFallbackClient:
    def __init__(self, fiat=None, crypto=None, fail_fiat=False, fail_crypto=False):
        self.fiat = fiat
        self.crypto = crypto
        self.fail_fiat = fail_fiat
        self.fail_crypto = fail_crypto

    def fetch_fiat(self):
        if self.fail_fiat:
            raise RateSourceError("open.er-api.com: сеть недоступна")
        return self.fiat

    def fetch_crypto(self):
        if self.fail_crypto:
            raise RateSourceError("CoinGecko: сеть недоступна")
        return self.crypto


def all_google_quotes(now=None):
    now = now or datetime.now(timezone.utc)
    quotes = {}
    for code, value in FIXTURE_FIATS.items():
        quotes[f"USD-{code}"] = GoogleQuote(Decimal(value), now, via="direct")
    for asset, value in FIXTURE_CRYPTO.items():
        quotes[f"{asset}-USD"] = GoogleQuote(Decimal(value), now, via="direct")
    return quotes


def fallback_fiat_payload():
    return {code: {"value": Decimal(v), "source": "fallback", "via": "open.er-api.com"}
            for code, v in FIXTURE_FIATS.items()}


def fallback_crypto_payload():
    return {asset: {"value": Decimal(v), "source": "fallback", "via": "CoinGecko"}
            for asset, v in FIXTURE_CRYPTO.items()}


class RateServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="shadow-rates-"))
        self.cache = self.tmp / "rates_cache.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all_google_refresh_and_cache(self):
        google = FakeGoogleClient(all_google_quotes())
        fallback = FakeFallbackClient(fail_fiat=True, fail_crypto=True)
        svc = RateService(ttl_seconds=300, cache_path=self.cache, client=google, fallback_client=fallback)
        self.assertTrue(svc.refresh_blocking())
        snap = svc.get_snapshot()
        self.assertEqual(snap["source"]["label"], "Google Finance")
        self.assertTrue(snap["source"]["all_google"])
        self.assertEqual(snap["source"]["google_count"], 22)
        self.assertEqual(snap["crypto"]["BTC"]["source"], "google")
        self.assertEqual(snap["source"]["google_via"], "Google Finance")
        self.assertEqual(snap["crypto"]["BTC"]["via"], "Google Finance (direct)")
        self.assertTrue(self.cache.exists())
        diag = svc.diagnostics()
        self.assertEqual(diag["last_error"], "")
        self.assertFalse(diag["refreshing"])
        self.assertEqual(diag["mode"], "direct")
        # Фолбэк не дёргался: все пары пришли из Google.
        self.assertTrue(fallback.fail_fiat and fallback.fail_crypto)

    def test_cache_is_loaded_by_new_service(self):
        svc = RateService(ttl_seconds=300, cache_path=self.cache,
                          client=FakeGoogleClient(all_google_quotes()),
                          fallback_client=FakeFallbackClient(fail_fiat=True, fail_crypto=True))
        svc.refresh_blocking()
        first = svc.get_snapshot()
        google2 = FakeGoogleClient({})
        svc2 = RateService(ttl_seconds=300, cache_path=self.cache, client=google2,
                           fallback_client=FakeFallbackClient(fail_fiat=True, fail_crypto=True))
        snap = svc2.bootstrap(background=False)
        self.assertEqual(snap["updated_at"], first["updated_at"])
        self.assertEqual(snap["source"]["label"], "Google Finance")
        self.assertEqual(svc2.get_snapshot()["fetched_ts"], first["fetched_ts"])

    def test_bootstrap_without_cache_uses_fallback(self):
        google = FakeGoogleClient({})
        fallback = FakeFallbackClient(fiat=fallback_fiat_payload(), crypto=fallback_crypto_payload())
        svc = RateService(ttl_seconds=300, cache_path=self.cache, client=google, fallback_client=fallback)
        snap = svc.bootstrap(background=False)
        self.assertEqual(snap["source"]["label"], "Резервный источник")
        self.assertEqual(snap["source"]["mode"], "fallback")
        self.assertEqual(snap["fiat"]["RUB"]["source"], "fallback")
        self.assertEqual(snap["crypto"]["BTC"]["source"], "fallback")
        self.assertEqual(snap["fiat"]["RUB"]["per_usd"], "90")
        self.assertEqual(google.calls, 0)

    def test_bootstrap_without_any_network_uses_emergency(self):
        svc = RateService(ttl_seconds=300, cache_path=self.cache, client=FakeGoogleClient({}),
                          fallback_client=FakeFallbackClient(fail_fiat=True, fail_crypto=True))
        snap = svc.bootstrap(background=False)
        self.assertEqual(snap["source"]["label"], "Резервный источник")
        self.assertEqual(snap["fiat"]["RUB"]["source"], "emergency")
        self.assertEqual(snap["crypto"]["USDT"]["source"], "emergency")
        self.assertNotEqual(svc.diagnostics()["last_error"], "")

    def test_partial_google_and_fallback(self):
        now = datetime.now(timezone.utc)
        google = FakeGoogleClient({"USD-RUB": GoogleQuote(Decimal("82.5"), now, via="jina")}, mode="jina")
        fallback = FakeFallbackClient(fiat=fallback_fiat_payload(), crypto=fallback_crypto_payload())
        svc = RateService(ttl_seconds=300, cache_path=self.cache, client=google, fallback_client=fallback)
        self.assertTrue(svc.refresh_blocking())
        snap = svc.get_snapshot()
        src = snap["source"]
        self.assertEqual(src["label"], "Google Finance + резерв")
        self.assertFalse(src["all_google"])
        self.assertEqual(src["google_count"], 1)
        self.assertEqual(src["fiat_google"], ["RUB"])
        self.assertEqual(snap["fiat"]["RUB"]["per_usd"], "82.5")
        self.assertEqual(snap["fiat"]["RUB"]["source"], "google")
        self.assertEqual(snap["fiat"]["KZT"]["source"], "fallback")
        self.assertEqual(snap["crypto"]["USDT"]["source"], "fallback")
        self.assertEqual(src["crypto_google"], [])

    def test_stale_google_quote_is_rejected(self):
        old = datetime.now(timezone.utc) - timedelta(days=30)
        quotes = all_google_quotes()
        quotes["USD-RUB"] = GoogleQuote(Decimal("1"), old, via="jina")        # старый фиат
        quotes["BTC-USD"] = GoogleQuote(Decimal("1"), old, via="jina")        # старая крипта
        google = FakeGoogleClient(quotes)
        fallback = FakeFallbackClient(fiat=fallback_fiat_payload(), crypto=fallback_crypto_payload())
        svc = RateService(ttl_seconds=300, cache_path=self.cache, client=google, fallback_client=fallback)
        self.assertTrue(svc.refresh_blocking())
        snap = svc.get_snapshot()
        self.assertEqual(snap["fiat"]["RUB"]["per_usd"], "90")
        self.assertEqual(snap["fiat"]["RUB"]["source"], "fallback")
        self.assertEqual(snap["crypto"]["BTC"]["usd"], "40000")
        self.assertEqual(snap["crypto"]["BTC"]["source"], "fallback")
        self.assertEqual(snap["source"]["google_count"], 20)

    def test_all_failed_keeps_previous_snapshot(self):
        google = FakeGoogleClient(all_google_quotes())
        fallback = FakeFallbackClient(fail_fiat=True, fail_crypto=True)
        svc = RateService(ttl_seconds=300, cache_path=self.cache, client=google, fallback_client=fallback)
        self.assertTrue(svc.refresh_blocking())
        first = svc.get_snapshot()
        svc.client = FakeGoogleClient({})
        self.assertFalse(svc.refresh_blocking())
        self.assertEqual(svc.get_snapshot(), first)
        self.assertIn("Google Finance", svc.diagnostics()["last_error"])

    def test_fallback_after_cache_keeps_google_values(self):
        google = FakeGoogleClient({"USD-RUB": GoogleQuote(Decimal("80"), via="direct")})
        fallback = FakeFallbackClient(fiat=fallback_fiat_payload(), crypto=fallback_crypto_payload())
        svc = RateService(ttl_seconds=300, cache_path=self.cache, client=google, fallback_client=fallback)
        self.assertTrue(svc.refresh_blocking())
        # Второй прогон: Google отдал только RUB, фолбэк для KZT упал → берём прошлый снимок.
        broken_fiat = dict(fallback_fiat_payload())
        broken_fiat.pop("KZT")
        google2 = FakeGoogleClient({"USD-RUB": GoogleQuote(Decimal("81"), via="direct")})
        fallback2 = FakeFallbackClient(fiat=broken_fiat, crypto=None, fail_crypto=True)
        svc.client = google2
        svc.fallback = fallback2
        self.assertTrue(svc.refresh_blocking())
        snap = svc.get_snapshot()
        self.assertEqual(snap["fiat"]["RUB"]["per_usd"], "81")
        self.assertEqual(snap["fiat"]["RUB"]["source"], "google")
        # KZT нет ни в Google, ни в фолбэке (там его удалили) → прошлый снимок.
        self.assertEqual(snap["fiat"]["KZT"]["source"], "cache")
        self.assertEqual(snap["fiat"]["KZT"]["per_usd"], "450")
        # Крипта: фолбэк упал, но в прошлом снимке были fallback-значения → cache.
        self.assertEqual(snap["crypto"]["BTC"]["source"], "cache")

    def test_static_service(self):
        snap = snapshot_from_rates(FIXTURE_FIATS, FIXTURE_CRYPTO)
        svc = StaticRateService(snap)
        self.assertIs(svc.get_snapshot(), snap)
        self.assertFalse(svc.refresh_async())
        self.assertFalse(svc.refresh_blocking())
        diag = svc.diagnostics()
        self.assertEqual(diag["mode"], "direct")
        self.assertFalse(diag["refreshing"])
        self.assertEqual(diag["ttl_seconds"], rates.config.RATE_TTL_SECONDS)

    def test_get_snapshot_triggers_async_refresh_when_aged(self):
        google = FakeGoogleClient(all_google_quotes())
        fallback = FakeFallbackClient(fiat=fallback_fiat_payload(), crypto=fallback_crypto_payload())
        svc = RateService(ttl_seconds=60, cache_path=self.cache, client=google, fallback_client=fallback)
        svc.refresh_blocking()
        svc._snapshot["fetched_ts"] = time.time() - 3600
        with mock.patch.object(svc, "refresh_async", return_value=False) as refresh:
            svc.get_snapshot()
        refresh.assert_called_once_with(force=False)


class LiveRatesTest(unittest.TestCase):
    def test_default_client_is_live_market(self):
        svc = RateService(ttl_seconds=180, cache_path=Path(tempfile.gettempdir()) / "shadow-live-test-cache.json")
        self.assertIsInstance(svc.client, rates.LiveMarketRatesClient)

    def test_live_fiat_from_open_er_api(self):
        payload = {"result": "success", "rates": {code: 10 + i for i, code in enumerate(rates.FIAT_CODES)}}
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, data=payload)) as get:
            result, errors = rates.fetch_live_fiat(timeout=1)
        self.assertEqual(errors, [])
        self.assertEqual(result["RUB"]["via"], "open.er-api.com")
        self.assertEqual(result["RUB"]["value"], Decimal("10"))
        self.assertEqual(get.call_count, 1)

    def test_live_fiat_falls_back_to_fawaz(self):
        usd = {code.lower(): 50 + i for i, code in enumerate(rates.FIAT_CODES)}
        with mock.patch("rates.requests.get", side_effect=[requests_connection_error(), FakeResponse(200, data={"usd": usd})]):
            result, errors = rates.fetch_live_fiat(timeout=1)
        self.assertEqual(result["KZT"]["via"], "fawazahmed0/currency-api")
        self.assertEqual(result["KZT"]["value"], Decimal("51"))
        self.assertTrue(errors)

    def test_live_crypto_from_coingecko_and_fawaz_fallback(self):
        data = {cg: {"usd": 100 + i} for i, cg in enumerate(dict.fromkeys(rates.COINGECKO_IDS.values()))}
        with mock.patch("rates.requests.get", return_value=FakeResponse(200, data=data)):
            result, errors = rates.fetch_live_crypto(timeout=1)
        self.assertEqual(errors, [])
        self.assertEqual(result["BTC"]["via"], "CoinGecko")
        self.assertEqual(result["USDT"]["value"], Decimal("100"))

        # CoinGecko упал: монеты добираются из fawazahmed0/currency-api, GRAM (TON) — из Coinlore
        usd = {key: Decimal(1) / Decimal(10) for key in rates.FAWAZ_CRYPTO_KEYS.values()}
        with mock.patch("rates.requests.get", side_effect=[
            requests_connection_error(),
            FakeResponse(200, data={"usd": usd}),
            FakeResponse(200, data=[{"price_usd": "0.73"}]),
        ]):
            result2, errors2 = rates.fetch_live_crypto(timeout=1)
        self.assertEqual(result2["BTC"]["via"], "fawazahmed0/currency-api")
        self.assertEqual(result2["BTC"]["value"], Decimal("10"))
        self.assertEqual(result2["GRAM"]["via"], "Coinlore")
        self.assertEqual(result2["GRAM"]["value"], Decimal("0.73"))
        self.assertTrue(errors2)

    def test_legacy_cache_without_version_is_ignored(self):
        cache = Path(tempfile.mkdtemp(prefix="shadow-cache-")) / "rates_cache.json"
        try:
            snap = snapshot_from_rates(FIXTURE_FIATS, FIXTURE_CRYPTO)
            legacy = dict(snap)
            legacy.pop("cache_version", None)
            cache.write_text(json.dumps(legacy), encoding="utf-8")
            svc = RateService(ttl_seconds=180, cache_path=cache)
            self.assertIsNone(svc._load_cache())
            # Новый формат кэша читается
            cache.write_text(json.dumps(snap), encoding="utf-8")
            self.assertIsNotNone(svc._load_cache())
        finally:
            shutil.rmtree(cache.parent, ignore_errors=True)

    def test_live_client_and_snapshot_label(self):
        fiat_payload = {"result": "success", "rates": {code: 70 + i for i, code in enumerate(rates.FIAT_CODES)}}
        crypto_payload = {cg: {"usd": 10 + i} for i, cg in enumerate(dict.fromkeys(rates.COINGECKO_IDS.values()))}

        def fake_get(url, **kwargs):
            if "open.er-api" in url:
                return FakeResponse(200, data=fiat_payload)
            if "coingecko" in url:
                return FakeResponse(200, data=crypto_payload)
            raise AssertionError(url)

        with mock.patch("rates.requests.get", side_effect=fake_get):
            quotes, errors, mode = rates.LiveMarketRatesClient(timeout=1).fetch_quotes()
        self.assertEqual(mode, "live")
        self.assertEqual(errors.get("fiat", ""), "")
        self.assertEqual(errors.get("crypto", ""), "")
        self.assertIn("USD-RUB", quotes)
        self.assertEqual(quotes["USD-RUB"].via, "open.er-api.com")
        self.assertEqual(quotes["BTC-USD"].via, "CoinGecko")
        snap = build_snapshot(
            {code: {"value": Decimal(70 + i), "source": "live", "via": "open.er-api.com"} for i, code in enumerate(rates.FIAT_CODES)},
            {asset: {"value": Decimal(10 + i), "source": "live", "via": "CoinGecko"} for i, asset in enumerate(rates.CRYPTO_CODES)},
            mode="live",
        )
        self.assertEqual(snap["source"]["label"], "Актуальные курсы")
        self.assertEqual(snap["source"]["live_count"], rates.TOTAL_RATE_ITEMS)
        self.assertEqual(len(snap["source"]["fiat_live"]), len(rates.FIAT_CODES))


def requests_connection_error():
    import requests
    return requests.ConnectionError("offline")


if __name__ == "__main__":
    unittest.main()
