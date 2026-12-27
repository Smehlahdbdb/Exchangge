# -*- coding: utf-8 -*-
"""Курсы ShadowEchange.

Приоритетный источник — Google Finance (котировки пар USD/<фиат> и <крипта>/USD).
Если Google Finance недоступен для конкретной пары (бот-проверка, устаревшая
котировка вроде TON-USD, отсутствие тикера USDT-USD), включается резервный
источник: open.er-api.com для фиата и CoinGecko для крипты. Источник каждой
котировки сохраняется в снимке курсов и виден администратору.
"""

import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

import requests

import config
import database
from constants import CRYPTO, FIATS

log = logging.getLogger(__name__)

FIAT_CODES = list(FIATS.keys())
CRYPTO_CODES = list(CRYPTO.keys())
TOTAL_RATE_ITEMS = len(FIAT_CODES) + len(CRYPTO_CODES)

GOOGLE_QUOTE_URL = "https://www.google.com/finance/quote/{pair}?hl=en&gl=US"
JINA_READER_URL = "https://r.jina.ai/https://www.google.com/finance/quote/{pair}"
SERPAPI_URL = "https://serpapi.com/search.json"
OPEN_ER_API_URL = "https://open.er-api.com/v6/latest/USD"
COINGECKO_URL = "https://api.coingecko.com/api/v3/simple/price"
FAWAZ_USD_URL = "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.json"
COINLORE_TON_URL = "https://api.coinlore.net/api/ticker/?id=54683"
# Версия формата кэша: старые снимки (например, с устаревшими котировками Google) игнорируются при старте.
CACHE_VERSION = 3
FAWAZ_CRYPTO_KEYS = {
    "USDT": "usdt", "BTC": "btc", "ETH": "eth", "TRX": "trx", "SOL": "sol",
    "BNB": "bnb", "XMR": "xmr", "ZEC": "zec", "LTC": "ltc",
}

COINGECKO_IDS = {
    "USDT": "tether",
    "BTC": "bitcoin",
    "ETH": "ethereum",
    "GRAM": "the-open-network",
    "TON": "the-open-network",
    "TRX": "tron",
    "SOL": "solana",
    "BNB": "binancecoin",
    "XMR": "monero",
    "ZEC": "zcash",
    "LTC": "litecoin",
}

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 ShadowEchange/1.0"
)

# Аварийный резерв используется только если нет ни Google, ни резервного API,
# ни прошлого кэша. Значения нужны, чтобы сайт не падал полностью.
EMERGENCY_FIAT_PER_USD = {
    "RUB": "83.05", "KZT": "464.38", "BYN": "3.03", "UAH": "45.24",
    "UZS": "12027.71", "KGS": "87.47", "TJS": "9.28", "TMT": "3.50",
    "AZN": "1.70", "AMD": "358.20", "GEL": "2.58", "MDL": "18.61",
}
EMERGENCY_CRYPTO_USD = {
    "USDT": "1.00", "BTC": "45394", "ETH": "1475.68", "GRAM": "0.72", "TON": "0.72",
    "TRX": "0.28", "SOL": "140", "BNB": "620", "XMR": "165", "ZEC": "42", "LTC": "85",
}


class RateSourceError(RuntimeError):
    pass


@dataclass
class GoogleQuote:
    price: Decimal
    quoted_at: datetime = None
    via: str = ""


def _q6(value):
    return Decimal(value).quantize(Decimal("0.000001"))


def _plain(value):
    text = format(Decimal(value), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _parse_number(value):
    if isinstance(value, (int, float, Decimal)):
        result = Decimal(str(value))
        if result.is_finite():
            return result
        raise RateSourceError("Некорректное числовое значение котировки")
    text = str(value or "").strip()
    if not text:
        raise RateSourceError("Пустая котировка")
    match = re.search(r"-?\d[\d\s\u00a0,]*(?:[.,]\d+)?", text)
    if not match:
        raise RateSourceError(f"Не удалось разобрать число: {text[:40]}")
    cleaned = match.group(0).replace("\u00a0", "").replace(" ", "").replace("−", "-")
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(",", "")
    elif re.match(r"^-?\d{1,3}(,\d{3})+(\.\d+)?$", cleaned):
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        result = Decimal(cleaned)
    except InvalidOperation:
        raise RateSourceError(f"Не удалось разобрать число: {text[:40]}")
    if not result.is_finite():
        raise RateSourceError("Некорректная котировка")
    return result


class GoogleFinanceClient:
    """Получает котировки Google Finance напрямую, через SerpAPI или Jina Reader."""

    def __init__(self, timeout=18, serpapi_key="", direct_enabled=True, jina_enabled=True):
        self.timeout = float(timeout)
        self.serpapi_key = (serpapi_key or "").strip()
        self.direct_enabled = bool(direct_enabled)
        self.jina_enabled = bool(jina_enabled)

    # -- отдельные транспорты -------------------------------------------------
    def quote_direct(self, pair):
        url = GOOGLE_QUOTE_URL.format(pair=pair)
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            resp = requests.get(url, headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            raise RateSourceError(f"Google Finance: сеть недоступна ({exc.__class__.__name__})")
        if resp.status_code != 200:
            raise RateSourceError(f"Google Finance: HTTP {resp.status_code}")
        html = resp.text or ""
        if "Verifying" in html[:5000] and "data-last-price" not in html:
            raise RateSourceError("Google Finance вернул страницу проверки браузера")
        match = re.search(r'data-last-price="([^"]+)"', html)
        if not match:
            raise RateSourceError("Google Finance: котировка не найдена на странице")
        price = _parse_number(match.group(1))
        if price <= 0:
            raise RateSourceError("Google Finance: нулевая котировка")
        quoted_at = None
        ts = re.search(r'data-last-normal-market-timestamp="(\d+)"', html)
        if ts:
            try:
                stamp = int(ts.group(1))
                if stamp > 10**12:
                    stamp /= 1000.0
                quoted_at = datetime.fromtimestamp(stamp, tz=timezone.utc)
            except (ValueError, OSError, OverflowError):
                quoted_at = None
        return GoogleQuote(price=price, quoted_at=quoted_at, via="direct")

    def quote_serpapi(self, pair):
        params = {
            "engine": "google_finance", "q": pair, "hl": "en",
            "api_key": self.serpapi_key,
        }
        try:
            resp = requests.get(SERPAPI_URL, params=params, timeout=self.timeout)
        except requests.RequestException as exc:
            raise RateSourceError(f"SerpAPI: сеть недоступна ({exc.__class__.__name__})")
        if resp.status_code != 200:
            raise RateSourceError(f"SerpAPI: HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError:
            raise RateSourceError("SerpAPI: некорректный JSON")
        if data.get("error"):
            raise RateSourceError(f"SerpAPI: {str(data['error'])[:160]}")
        summary = data.get("summary") or {}
        raw_price = summary.get("extracted_price")
        if raw_price is None:
            raw_price = summary.get("price")
        if raw_price is None:
            raw_price = data.get("price")
        if raw_price is None:
            raise RateSourceError("SerpAPI: котировка не найдена в ответе")
        price = _parse_number(raw_price)
        if price <= 0:
            raise RateSourceError("SerpAPI: нулевая котировка")
        quoted_at = None
        raw_ts = summary.get("timestamp") or summary.get("date")
        if isinstance(raw_ts, (int, float)):
            try:
                stamp = float(raw_ts)
                if stamp > 10**12:
                    stamp /= 1000.0
                quoted_at = datetime.fromtimestamp(stamp, tz=timezone.utc)
            except (ValueError, OSError, OverflowError):
                quoted_at = None
        elif isinstance(raw_ts, str):
            try:
                quoted_at = database.parse_iso(raw_ts)
            except Exception:
                quoted_at = None
        return GoogleQuote(price=price, quoted_at=quoted_at, via="serpapi")

    @staticmethod
    def parse_jina_markdown(text, now=None):
        """Разбирает Markdown-ответ Jina Reader для страницы Google Finance."""
        now = now or datetime.now(timezone.utc)
        marker = (text or "").find("Markdown Content:")
        if marker < 0:
            raise RateSourceError("Jina Reader: в ответе нет Markdown Content")
        body = text[marker + len("Markdown Content:"):marker + 18000]
        match = re.search(r"\n# ([^\n]+)\n+([0-9][0-9.,]*[0-9])\n", body)
        if not match:
            raise RateSourceError("Jina Reader: Google Finance не вернул котировку (нет тикера?)")
        price = _parse_number(match.group(2))
        if price <= 0:
            raise RateSourceError("Jina Reader: нулевая котировка")
        after = body[match.end():match.end() + 320]
        quoted_at = None
        if "Today" in after:
            quoted_at = now
        else:
            date_match = re.search(
                r"([A-Z][a-z]{2}) (\d{1,2}), (\d{1,2}):(\d{2}):(\d{2}) (AM|PM) UTC", after
            )
            if date_match:
                months = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
                          "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}
                try:
                    hour = int(date_match.group(3)) % 12
                    if date_match.group(6) == "PM":
                        hour += 12
                    quoted_at = datetime(
                        now.year, months[date_match.group(1)], int(date_match.group(2)),
                        hour, int(date_match.group(4)), int(date_match.group(5)), tzinfo=timezone.utc,
                    )
                    if quoted_at > now + timedelta(days=2):
                        quoted_at = quoted_at.replace(year=now.year - 1)
                except (ValueError, KeyError):
                    quoted_at = None
        return GoogleQuote(price=price, quoted_at=quoted_at, via="jina")

    def quote_jina(self, pair):
        url = JINA_READER_URL.format(pair=pair)
        headers = {"User-Agent": "ShadowEchange/1.0", "Accept": "text/plain"}
        try:
            resp = requests.get(url, headers=headers, timeout=max(self.timeout, 25))
        except requests.RequestException as exc:
            raise RateSourceError(f"Jina Reader: сеть недоступна ({exc.__class__.__name__})")
        if resp.status_code == 429:
            raise RateSourceError("Jina Reader: превышен лимит запросов (HTTP 429)")
        if resp.status_code != 200:
            raise RateSourceError(f"Jina Reader: HTTP {resp.status_code}")
        return self.parse_jina_markdown(resp.text)

    # -- выбор транспорта и пакетная загрузка --------------------------------
    def quote(self, pair, mode):
        if mode == "direct":
            return self.quote_direct(pair)
        if mode == "serpapi":
            return self.quote_serpapi(pair)
        if mode == "jina":
            return self.quote_jina(pair)
        raise RateSourceError(f"Неизвестный транспорт Google Finance: {mode}")

    def choose_mode(self):
        if self.serpapi_key:
            return "serpapi"
        errors = []
        if self.direct_enabled:
            try:
                self.quote_direct("USD-RUB")
                return "direct"
            except RateSourceError as exc:
                errors.append(str(exc))
        if self.jina_enabled:
            # Jina Reader — публичный рендерер страниц Google Finance.
            return "jina"
        raise RateSourceError("; ".join(errors) or "Google Finance отключён в настройках")

    def fetch_quotes(self, pairs):
        """Возвращает (quotes, errors, mode). Не бросает исключения наружу."""
        quotes, errors = {}, {}
        try:
            mode = self.choose_mode()
        except RateSourceError as exc:
            return {}, {pair: str(exc) for pair in pairs}, "unavailable"
        workers = {"direct": 6, "serpapi": 5, "jina": 3}.get(mode, 3)
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gfinance") as pool:
            futures = {pool.submit(self.quote, pair, mode): pair for pair in pairs}
            for future in as_completed(futures):
                pair = futures[future]
                try:
                    quotes[pair] = future.result()
                except Exception as exc:  # noqa: BLE001 — источник не должен ронять сервис
                    errors[pair] = str(exc)
        return quotes, errors, mode


def _fetch_fawaz_usd(timeout=10):
    resp = requests.get(FAWAZ_USD_URL, timeout=timeout, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    if resp.status_code != 200:
        raise RateSourceError(f"fawazahmed0/currency-api: HTTP {resp.status_code}")
    data = resp.json()
    usd = data.get("usd") if isinstance(data, dict) else None
    if not isinstance(usd, dict):
        raise RateSourceError("fawazahmed0/currency-api: некорректный ответ")
    return usd


def fetch_live_fiat(timeout=10):
    """Актуальный фиат: open.er-api.com (обновление раз в сутки), резерв — fawazahmed0/currency-api."""
    result = {}
    errors = []
    try:
        resp = requests.get(OPEN_ER_API_URL, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            raise RateSourceError(f"open.er-api.com: HTTP {resp.status_code}")
        data = resp.json()
        if data.get("result") != "success":
            raise RateSourceError("open.er-api.com: ошибка ответа")
        rates = data.get("rates") or {}
        for code in FIAT_CODES:
            try:
                value = Decimal(str(rates[code]))
            except (KeyError, InvalidOperation, ValueError):
                continue
            if value > 0:
                result[code] = {"value": value, "via": "open.er-api.com"}
    except (requests.RequestException, ValueError, RateSourceError) as exc:
        errors.append(f"open.er-api.com: {exc}")
    if len(result) < len(FIAT_CODES):
        try:
            usd = _fetch_fawaz_usd(timeout)
            for code in FIAT_CODES:
                if code in result:
                    continue
                try:
                    value = Decimal(str(usd[code.lower()]))
                except (KeyError, InvalidOperation, ValueError):
                    continue
                if value > 0:
                    result[code] = {"value": value, "via": "fawazahmed0/currency-api"}
        except (requests.RequestException, ValueError, RateSourceError) as exc:
            errors.append(f"fawazahmed0/currency-api: {exc}")
    if not result:
        raise RateSourceError("; ".join(errors) or "Нет данных по фиату")
    return result, errors


def fetch_live_crypto(timeout=10):
    """Актуальная крипта: CoinGecko (онлайн, обновление каждую минуту), резерв — fawazahmed0/currency-api."""
    result = {}
    errors = []
    params = {"ids": ",".join(dict.fromkeys(COINGECKO_IDS.values())), "vs_currencies": "usd"}
    try:
        resp = requests.get(COINGECKO_URL, params=params, timeout=timeout,
                            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        if resp.status_code != 200:
            raise RateSourceError(f"CoinGecko: HTTP {resp.status_code}")
        data = resp.json()
        if not isinstance(data, dict):
            raise RateSourceError("CoinGecko: некорректный JSON")
        for asset, cg_id in COINGECKO_IDS.items():
            try:
                value = Decimal(str(data[cg_id]["usd"]))
            except (KeyError, TypeError, InvalidOperation, ValueError):
                continue
            if value > 0:
                result[asset] = {"value": value, "via": "CoinGecko"}
    except (requests.RequestException, ValueError, RateSourceError) as exc:
        errors.append(f"CoinGecko: {exc}")
    if len(result) < len(CRYPTO_CODES):
        try:
            usd = _fetch_fawaz_usd(timeout)
            for asset in CRYPTO_CODES:
                if asset in result:
                    continue
                key = FAWAZ_CRYPTO_KEYS.get(asset)
                if not key:
                    continue
                try:
                    per_usd = Decimal(str(usd[key]))
                except (KeyError, InvalidOperation, ValueError):
                    continue
                if per_usd > 0:
                    result[asset] = {"value": Decimal(1) / per_usd, "via": "fawazahmed0/currency-api"}
        except (requests.RequestException, ValueError, RateSourceError) as exc:
            errors.append(f"fawazahmed0/currency-api: {exc}")
    # GRAM в проекте соответствует TON (the-open-network); в fawazahmed0 его нет — добираем из Coinlore.
    if "GRAM" not in result:
        try:
            resp = requests.get(COINLORE_TON_URL, timeout=timeout, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, list) and data:
                    value = Decimal(str(data[0].get("price_usd")))
                    if value > 0:
                        result["GRAM"] = {"value": value, "via": "Coinlore"}
        except (requests.RequestException, ValueError, InvalidOperation, TypeError) as exc:
            errors.append(f"Coinlore: {exc}")
    if not result:
        raise RateSourceError("; ".join(errors) or "Нет данных по крипте")
    return result, errors


class LiveMarketRatesClient:
    """Основной источник актуальных курсов: open.er-api.com + CoinGecko (+ fawazahmed0 как резерв)."""

    def __init__(self, timeout=10, enabled=True):
        self.timeout = float(timeout)
        self.enabled = bool(enabled)

    def fetch_quotes(self, pairs=None):
        if not self.enabled:
            raise RateSourceError("Live-источник курсов отключён")
        now = datetime.now(timezone.utc)
        errors = {}
        fiat_res = crypto_res = None
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="live-rates") as pool:
            f_fiat = pool.submit(fetch_live_fiat, self.timeout)
            f_crypto = pool.submit(fetch_live_crypto, self.timeout)
            try:
                fiat_res, fiat_errs = f_fiat.result()
                for err in fiat_errs:
                    errors["fiat"] = errors.get("fiat", "") + ("; " if "fiat" in errors else "") + err
            except Exception as exc:  # noqa: BLE001
                errors["fiat"] = str(exc)
            try:
                crypto_res, crypto_errs = f_crypto.result()
                for err in crypto_errs:
                    errors["crypto"] = errors.get("crypto", "") + ("; " if "crypto" in errors else "") + err
            except Exception as exc:  # noqa: BLE001
                errors["crypto"] = str(exc)
        quotes = {}
        for code, item in (fiat_res or {}).items():
            quotes[f"USD-{code}"] = GoogleQuote(Decimal(item["value"]), now, via=item["via"])
        for asset, item in (crypto_res or {}).items():
            quotes[f"{asset}-USD"] = GoogleQuote(Decimal(item["value"]), now, via=item["via"])
        if not quotes:
            raise RateSourceError("; ".join(filter(None, errors.values())) or "Нет данных")
        return quotes, errors, "live"


class FallbackRatesClient:
    """Резервные источники: open.er-api.com (фиат) и CoinGecko (крипта)."""

    def __init__(self, timeout=8, enabled=True):
        self.timeout = float(timeout)
        self.enabled = bool(enabled)

    def fetch_fiat(self):
        if not self.enabled:
            raise RateSourceError("Резервный источник фиата отключён")
        try:
            resp = requests.get(OPEN_ER_API_URL, timeout=self.timeout,
                                headers={"User-Agent": "ShadowEchange/1.0"})
            if resp.status_code != 200:
                raise RateSourceError(f"open.er-api.com: HTTP {resp.status_code}")
            data = resp.json()
        except requests.RequestException as exc:
            raise RateSourceError(f"open.er-api.com: сеть недоступна ({exc.__class__.__name__})")
        except ValueError:
            raise RateSourceError("open.er-api.com: некорректный JSON")
        if data.get("result") != "success":
            raise RateSourceError("open.er-api.com: ошибка ответа")
        rates = data.get("rates") or {}
        result = {}
        for code in FIAT_CODES:
            try:
                value = Decimal(str(rates[code]))
            except (KeyError, InvalidOperation, ValueError):
                continue
            if value > 0:
                result[code] = {"value": value, "source": "fallback", "via": "open.er-api.com"}
        if not result:
            raise RateSourceError("open.er-api.com: нет нужных валют")
        return result

    def fetch_crypto(self):
        if not self.enabled:
            raise RateSourceError("Резервный источник крипты отключён")
        params = {"ids": ",".join(COINGECKO_IDS.values()), "vs_currencies": "usd"}
        try:
            resp = requests.get(COINGECKO_URL, params=params, timeout=self.timeout,
                                headers={"User-Agent": "ShadowEchange/1.0", "Accept": "application/json"})
            if resp.status_code != 200:
                raise RateSourceError(f"CoinGecko: HTTP {resp.status_code}")
            data = resp.json()
        except requests.RequestException as exc:
            raise RateSourceError(f"CoinGecko: сеть недоступна ({exc.__class__.__name__})")
        except ValueError:
            raise RateSourceError("CoinGecko: некорректный JSON")
        result = {}
        for asset, cg_id in COINGECKO_IDS.items():
            try:
                value = Decimal(str(data[cg_id]["usd"]))
            except (KeyError, TypeError, InvalidOperation, ValueError):
                continue
            if value > 0:
                result[asset] = {"value": value, "source": "fallback", "via": "CoinGecko"}
        if not result:
            raise RateSourceError("CoinGecko: нет нужных активов")
        return result


def _google_mode_label(mode):
    return {
        "live": "Актуальные курсы",
        "direct": "Google Finance",
        "serpapi": "Google Finance (SerpAPI)",
        "jina": "Google Finance (Jina Reader)",
    }.get(mode, "Google Finance")


def validate_google_quote(pair, quote, now=None):
    now = now or datetime.now(timezone.utc)
    if quote is None or quote.price is None or quote.price <= 0:
        raise RateSourceError("Нулевая котировка Google Finance")
    if quote.quoted_at:
        age = now - quote.quoted_at
        limit = timedelta(hours=72) if pair.endswith("-USD") else timedelta(days=10)
        if age > limit:
            raise RateSourceError(
                f"Устаревшая котировка Google Finance от {quote.quoted_at:%d.%m.%Y %H:%M} UTC"
            )
    return quote.price


def build_snapshot(fiat_values, crypto_values, fetched_ts=None, mode="", now_func=None):
    """Собирает снимок курсов. fiat_values: код -> {value, source, via}."""
    fetched_ts = float(fetched_ts or time.time())
    now_dt = datetime.fromtimestamp(fetched_ts, tz=timezone.utc)
    fiat, crypto = {}, {}
    for code in FIAT_CODES:
        item = fiat_values.get(code)
        if not item:
            item = {"value": Decimal(EMERGENCY_FIAT_PER_USD[code]), "source": "emergency",
                    "via": "аварийный резерв"}
        fiat[code] = {
            "per_usd": _plain(_q6(item["value"])),
            "source": item.get("source", "unknown"),
            "via": item.get("via", ""),
        }
    for asset in CRYPTO_CODES:
        item = crypto_values.get(asset)
        if not item:
            item = {"value": Decimal(EMERGENCY_CRYPTO_USD[asset]), "source": "emergency",
                    "via": "аварийный резерв"}
        crypto[asset] = {
            "usd": _plain(_q6(item["value"])),
            "source": item.get("source", "unknown"),
            "via": item.get("via", ""),
        }

    fiat_google = [c for c in FIAT_CODES if fiat[c]["source"] == "google"]
    crypto_google = [c for c in CRYPTO_CODES if crypto[c]["source"] == "google"]
    fiat_other = [c for c in FIAT_CODES if fiat[c]["source"] != "google"]
    crypto_other = [c for c in CRYPTO_CODES if crypto[c]["source"] != "google"]
    google_count = len(fiat_google) + len(crypto_google)
    all_google = google_count == TOTAL_RATE_ITEMS
    fiat_live = [c for c in FIAT_CODES if fiat[c]["source"] == "live"]
    crypto_live = [a for a in CRYPTO_CODES if crypto[a]["source"] == "live"]
    live_count = len(fiat_live) + len(crypto_live)
    if mode == "live":
        fiat_other = [c for c in FIAT_CODES if fiat[c]["source"] != "live"]
        crypto_other = [a for a in CRYPTO_CODES if crypto[a]["source"] != "live"]
        all_live = live_count == TOTAL_RATE_ITEMS
        label = "Актуальные курсы" if all_live else "Актуальные курсы + резерв"
        note = (
            "Фиат: open.er-api.com (резерв — fawazahmed0/currency-api). "
            "Крипта: CoinGecko (резерв — fawazahmed0/currency-api). "
            f"Актуальных котировок: {live_count}/{TOTAL_RATE_ITEMS}."
        )
    elif all_google:
        label = "Google Finance"
        note = "Все котировки получены из Google Finance."
    elif google_count > 0:
        label = "Google Finance + резерв"
        note = (
            "Google Finance: " + f"{len(fiat_google)}/{len(FIAT_CODES)} валют и "
            f"{len(crypto_google)}/{len(CRYPTO_CODES)} криптоактивов. "
            "Для остальных пар автоматически используется резервный источник."
        )
    else:
        label = "Резервный источник"
        note = "Используются резервные котировки."

    return {
        "cache_version": CACHE_VERSION,
        "fetched_ts": fetched_ts,
        "updated_at": database.iso(now_dt),
        "fee_percent": _plain(config.FEE_PERCENT),
        "fiat": fiat,
        "crypto": crypto,
        "stale": False,
        "source": {
            "label": label,
            "all_google": all_google,
            "google_used": google_count > 0,
            "google_count": google_count,
            "total_count": TOTAL_RATE_ITEMS,
            "fiat_google": fiat_google,
            "crypto_google": crypto_google,
            "fiat_other": fiat_other,
            "crypto_other": crypto_other,
            "mode": mode,
            "google_via": _google_mode_label(mode),
            "live_used": live_count > 0,
            "live_count": live_count,
            "fiat_live": fiat_live,
            "crypto_live": crypto_live,
            "note": note,
        },
    }


def snapshot_from_rates(fiat_per_usd, crypto_usd, source="google", via="test"):
    """Удобный конструктор снимка (для тестов и демо)."""
    fiat_values = {code: {"value": Decimal(str(value)), "source": source, "via": via}
                   for code, value in fiat_per_usd.items()}
    crypto_values = {asset: {"value": Decimal(str(value)), "source": source, "via": via}
                     for asset, value in crypto_usd.items()}
    return build_snapshot(fiat_values, crypto_values, mode="direct" if source == "google" else "fallback")


class RateService:
    """Потокобезопасный сервис курсов с кэшем на диске и фоновым обновлением."""

    def __init__(self, ttl_seconds=None, retry_after=None, cache_path=None, client=None,
                 fallback_client=None, boot_timeout=6):
        self.ttl_seconds = int(ttl_seconds or config.RATE_TTL_SECONDS)
        self.retry_after = int(retry_after or config.RATE_RETRY_AFTER_SECONDS)
        self.cache_path = Path(cache_path) if cache_path else Path(database.get_instance_dir()) / "rates_cache.json"
        self.client = client or LiveMarketRatesClient(timeout=config.RATE_HTTP_TIMEOUT)
        self.fallback = fallback_client or FallbackRatesClient(
            timeout=min(boot_timeout, config.RATE_HTTP_TIMEOUT),
            enabled=config.RATE_FALLBACK_ENABLED,
        )
        self._snapshot = None
        self._lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._refreshing = False
        self._last_attempt_ts = 0.0
        self._last_error = ""
        self._booted = False

    # -- публичные методы -----------------------------------------------------
    def bootstrap(self, background=True):
        """Загружает кэш или быстро собирает резервный снимок; Google — в фоне."""
        if self._booted:
            return self.get_snapshot()
        self._booted = True
        cached = self._load_cache()
        if cached is not None:
            with self._lock:
                self._snapshot = cached
            if background and self._age(cached) > self.ttl_seconds:
                self.refresh_async(force=True)
            return cached

        # Нет кэша: быстро получаем резервные курсы, чтобы страница открылась сразу.
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="rate-boot") as pool:
            f_fiat = pool.submit(self._safe_fetch, self.fallback.fetch_fiat)
            f_crypto = pool.submit(self._safe_fetch, self.fallback.fetch_crypto)
            fiat_fb, fiat_err = f_fiat.result()
            crypto_fb, crypto_err = f_crypto.result()
        fiat_values, crypto_values = {}, {}
        for code in FIAT_CODES:
            if fiat_fb and code in fiat_fb:
                fiat_values[code] = fiat_fb[code]
            else:
                fiat_values[code] = {"value": Decimal(EMERGENCY_FIAT_PER_USD[code]),
                                     "source": "emergency", "via": "аварийный резерв"}
        for asset in CRYPTO_CODES:
            if crypto_fb and asset in crypto_fb:
                crypto_values[asset] = crypto_fb[asset]
            else:
                crypto_values[asset] = {"value": Decimal(EMERGENCY_CRYPTO_USD[asset]),
                                        "source": "emergency", "via": "аварийный резерв"}
        snap = build_snapshot(fiat_values, crypto_values, mode="fallback")
        if not fiat_fb and not crypto_fb:
            self._last_error = "; ".join(filter(None, [fiat_err, crypto_err]))
        with self._lock:
            self._snapshot = snap
        self._save_cache(snap)
        if background:
            self.refresh_async(force=True)
        return snap

    def get_snapshot(self):
        with self._lock:
            snap = self._snapshot
        if snap is None:
            snap = self.bootstrap(background=True)
            with self._lock:
                snap = self._snapshot
        if self._age(snap) > self.ttl_seconds:
            self.refresh_async(force=False)
        return snap

    def refresh_async(self, force=True):
        with self._lock:
            if self._refreshing:
                return False
            now = time.time()
            if not force and (now - self._last_attempt_ts) < self.retry_after:
                return False
            self._refreshing = True
        thread = threading.Thread(target=self._async_worker, name="shadow-rates-refresh", daemon=True)
        thread.start()
        return True

    def refresh_blocking(self, force=True, wait_timeout=180):
        acquired = self._refresh_lock.acquire(timeout=wait_timeout)
        if not acquired:
            return False
        with self._lock:
            self._refreshing = True
        try:
            self._last_attempt_ts = time.time()
            return self._perform_refresh()
        finally:
            with self._lock:
                self._refreshing = False
            self._refresh_lock.release()

    def diagnostics(self):
        with self._lock:
            snap = self._snapshot
            return {
                "fetched_ts": snap.get("fetched_ts") if snap else 0,
                "updated_at": snap.get("updated_at") if snap else "",
                "age_seconds": int(self._age(snap)) if snap else None,
                "ttl_seconds": self.ttl_seconds,
                "refreshing": self._refreshing,
                "last_attempt_ts": self._last_attempt_ts,
                "last_error": self._last_error,
                "mode": (snap.get("source") or {}).get("mode", "") if snap else "",
            }

    # -- внутреннее -----------------------------------------------------------
    @staticmethod
    def _age(snapshot):
        return time.time() - float(snapshot.get("fetched_ts") or 0)

    @staticmethod
    def _safe_fetch(func):
        try:
            return func(), None
        except Exception as exc:  # noqa: BLE001
            return None, str(exc)

    def _async_worker(self):
        if not self._refresh_lock.acquire(blocking=False):
            with self._lock:
                self._refreshing = False
            return
        try:
            self._last_attempt_ts = time.time()
            self._perform_refresh()
        finally:
            with self._lock:
                self._refreshing = False
            self._refresh_lock.release()

    def _perform_refresh(self):
        now_dt = datetime.now(timezone.utc)
        pairs = [f"USD-{code}" for code in FIAT_CODES] + [f"{asset}-USD" for asset in CRYPTO_CODES]
        try:
            quotes, errors, mode = self.client.fetch_quotes(pairs)
        except Exception as exc:  # noqa: BLE001
            quotes, errors, mode = {}, {pair: str(exc) for pair in pairs}, "error"
        fiat_values, crypto_values = {}, {}
        google_errors = dict(errors)
        for pair, quote in quotes.items():
            try:
                price = validate_google_quote(pair, quote, now_dt)
            except RateSourceError as exc:
                google_errors[pair] = str(exc)
                continue
            if mode == "live":
                item = {"value": price, "source": "live", "via": quote.via}
            else:
                item = {"value": price, "source": "google",
                        "via": f"{_google_mode_label(mode)} ({quote.via})"}
            if pair.startswith("USD-"):
                fiat_values[pair[4:]] = item
            elif pair.endswith("-USD"):
                crypto_values[pair[:-4]] = item
        if "GRAM" not in crypto_values and mode != "live":
            try:
                quote = self.client.quote("TON-USD", mode if quotes else "direct")
                price = validate_google_quote("TON-USD", quote, now_dt)
                crypto_values["GRAM"] = {"value": price, "source": "google", "via": "TON-USD"}
            except Exception:
                pass

        # Резервные источники запрашиваем только для недостающих позиций.
        fiat_fb = crypto_fb = None
        fiat_fb_error = crypto_fb_error = ""
        if len(fiat_values) < len(FIAT_CODES):
            fiat_fb, fiat_fb_error = self._safe_fetch(self.fallback.fetch_fiat)
        if len(crypto_values) < len(CRYPTO_CODES):
            crypto_fb, crypto_fb_error = self._safe_fetch(self.fallback.fetch_crypto)

        with self._lock:
            previous = self._snapshot or {}
        prev_fiat = previous.get("fiat", {})
        prev_crypto = previous.get("crypto", {})

        # Если Google и оба резервных источника недоступны, не подменяем прошлый
        # снимок свежим временем — просто сообщаем об ошибке и повторим позже.
        if not fiat_values and not crypto_values and fiat_fb is None and crypto_fb is None and previous:
            parts = []
            if errors:
                sample = "; ".join(f"{k}: {v}" for k, v in list(errors.items())[:3])
                parts.append(f"Google Finance: {sample}")
            parts.extend(filter(None, [fiat_fb_error, crypto_fb_error]))
            self._last_error = "; ".join(parts)
            return False

        for code in FIAT_CODES:
            if code in fiat_values:
                continue
            if fiat_fb and code in fiat_fb:
                fiat_values[code] = fiat_fb[code]
            elif prev_fiat.get(code) and prev_fiat[code].get("source") != "emergency":
                fiat_values[code] = {"value": Decimal(prev_fiat[code]["per_usd"]), "source": "cache",
                                     "via": "прошлый снимок"}
            elif fiat_fb is None and previous and code in prev_fiat:
                fiat_values[code] = {"value": Decimal(prev_fiat[code]["per_usd"]), "source": "cache",
                                     "via": "прошлый снимок"}
            else:
                fiat_values[code] = {"value": Decimal(EMERGENCY_FIAT_PER_USD[code]),
                                     "source": "emergency", "via": "аварийный резерв"}
        for asset in CRYPTO_CODES:
            if asset in crypto_values:
                continue
            if crypto_fb and asset in crypto_fb:
                crypto_values[asset] = crypto_fb[asset]
            elif prev_crypto.get(asset) and prev_crypto[asset].get("source") != "emergency":
                crypto_values[asset] = {"value": Decimal(prev_crypto[asset]["usd"]), "source": "cache",
                                        "via": "прошлый снимок"}
            elif crypto_fb is None and previous and asset in prev_crypto:
                crypto_values[asset] = {"value": Decimal(prev_crypto[asset]["usd"]), "source": "cache",
                                        "via": "прошлый снимок"}
            else:
                crypto_values[asset] = {"value": Decimal(EMERGENCY_CRYPTO_USD[asset]),
                                        "source": "emergency", "via": "аварийный резерв"}

        snap = build_snapshot(fiat_values, crypto_values, mode=mode)
        if len(google_errors) == len(pairs):
            sample = "; ".join(f"{k}: {v}" for k, v in list(google_errors.items())[:4])
            provider = "Актуальные курсы" if mode == "live" else "Google Finance"
            error_text = f"{provider} недоступны: {sample}"
            if fiat_fb_error:
                error_text += f"; {fiat_fb_error}"
            self._last_error = error_text
        else:
            self._last_error = ""
        with self._lock:
            self._snapshot = snap
        self._save_cache(snap)
        return True

    def _load_cache(self):
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        # Старый кэш (без версии или от прежних источников Google/Jina) не используем:
        # после обновления сразу подтягиваются актуальные курсы.
        if data.get("cache_version") != CACHE_VERSION:
            return None
        if not data.get("fetched_ts") or not isinstance(data.get("fiat"), dict) or not isinstance(data.get("crypto"), dict):
            return None
        if any(code not in data["fiat"] for code in FIAT_CODES):
            return None
        if any(asset not in data["crypto"] for asset in CRYPTO_CODES):
            return None
        data.setdefault("source", {})
        data.setdefault("updated_at", database.iso(datetime.fromtimestamp(data["fetched_ts"], tz=timezone.utc)))
        return data

    def _save_cache(self, snapshot):
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.cache_path)
        except OSError as exc:
            log.warning("Не удалось сохранить кэш курсов: %s", exc)


class StaticRateService:
    """Сервис с заранее заданным снимком — для тестов и демо-режима."""

    def __init__(self, snapshot):
        self.snapshot = snapshot

    def get_snapshot(self):
        return self.snapshot

    def refresh_async(self, force=True):
        return False

    def refresh_blocking(self, force=True, wait_timeout=0):
        return False

    def diagnostics(self):
        return {
            "fetched_ts": self.snapshot.get("fetched_ts", 0),
            "updated_at": self.snapshot.get("updated_at", ""),
            "age_seconds": 0,
            "ttl_seconds": config.RATE_TTL_SECONDS,
            "refreshing": False,
            "last_attempt_ts": self.snapshot.get("fetched_ts", 0),
            "last_error": "",
            "mode": (self.snapshot.get("source") or {}).get("mode", "static"),
        }


def get_service():
    """Ленивый сервис для процессов вне Flask (Telegram-бот, manage.py)."""
    service = RateService()
    service.bootstrap(background=True)
    return service
