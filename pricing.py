# -*- coding: utf-8 -*-
"""Расчёт курса ShadowEchange.

Внутренняя маржа уже включена в отображаемый курс.
Продажа: клиентский курс = базовый × (1 − маржа).
Покупка: клиент получает (1 − маржа) от базового количества.
Обмен криптовалют: клиент получает (1 − маржа) от кросс-курса.
"""

from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP

import runtime_settings
from constants import CRYPTO, FIATS

RATE_PLACES = Decimal("0.000001")
CRYPTO_STEP = {asset: Decimal(1).scaleb(-info["decimals"]) for asset, info in CRYPTO.items()}
FIAT_STEP = Decimal("0.01")


class PricingError(ValueError):
    def __init__(self, message, code="invalid_amount", field="amount"):
        super().__init__(message)
        self.message = message
        self.code = code
        self.field = field


def D(value):
    if isinstance(value, Decimal):
        return value
    text = str(value if value is not None else "").strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if not text:
        return Decimal("0")
    try:
        result = Decimal(text)
    except (InvalidOperation, ValueError):
        raise PricingError("Некорректная сумма")
    if not result.is_finite():
        raise PricingError("Некорректная сумма")
    return result


def _plain(value):
    """Decimal -> строка без экспоненты и лишних нулей."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def q_rate(value):
    return D(value).quantize(RATE_PLACES, rounding=ROUND_HALF_UP)


def q_fiat(value, rounding=ROUND_HALF_UP):
    return D(value).quantize(FIAT_STEP, rounding=rounding)


def q_crypto(value, asset, rounding=ROUND_DOWN):
    step = CRYPTO_STEP.get(asset, Decimal("0.000001"))
    return D(value).quantize(step, rounding=rounding)


def _fee_ratio(fee_percent):
    return D(fee_percent) / Decimal("100")


def _limits_send(direction, asset, fiat, snapshot, min_usd, max_usd):
    crypto_usd = D(snapshot["crypto"][asset]["usd"])
    per_usd = D(snapshot["fiat"][fiat]["per_usd"])
    if direction == "sell":
        return (
            q_crypto(D(min_usd) / crypto_usd, asset, ROUND_HALF_UP),
            q_crypto(D(max_usd) / crypto_usd, asset, ROUND_HALF_UP),
        )
    return (
        q_fiat(D(min_usd) * per_usd, ROUND_HALF_UP),
        q_fiat(D(max_usd) * per_usd, ROUND_HALF_UP),
    )


def _crypto_usd(snapshot, asset):
    try:
        value = D(snapshot["crypto"][asset]["usd"])
    except (KeyError, TypeError):
        raise PricingError("Курс для выбранной пары временно недоступен", "rate_unavailable", "amount")
    if value <= 0:
        raise PricingError("Курс для выбранной пары временно недоступен", "rate_unavailable", "amount")
    return value


def calculate_quote(direction, asset, fiat, raw_amount, snapshot, fee_percent=None,
                    min_usd=None, max_usd=None, receive_asset=None):
    """Возвращает зафиксированный расчёт сделки (все суммы — строки Decimal)."""
    fee_percent = D(runtime_settings.get_fee_percent() if fee_percent is None else fee_percent)
    min_usd = D(runtime_settings.get_min_order_usd() if min_usd is None else min_usd)
    max_usd = D(runtime_settings.get_max_order_usd() if max_usd is None else max_usd)
    receive_asset = (receive_asset or "").upper()

    if direction not in ("sell", "buy", "swap"):
        raise PricingError("Неизвестное направление обмена", "invalid_direction", "direction")
    if asset not in CRYPTO:
        raise PricingError("Выберите криптовалюту из списка", "invalid_asset", "asset")
    if direction != "swap" and fiat not in FIATS:
        raise PricingError("Выберите валюту из списка", "invalid_fiat", "fiat")
    if direction == "swap":
        if receive_asset not in CRYPTO:
            raise PricingError("Выберите криптовалюту получения", "invalid_receive_asset", "receive_asset")
        if receive_asset == asset:
            raise PricingError("Для обмена выберите две разные криптовалюты", "same_asset", "receive_asset")
    if not (0 <= fee_percent <= 50):
        raise PricingError("Некорректная маржа сервиса", "invalid_fee", "amount")

    amount = D(raw_amount)
    if amount <= 0:
        raise PricingError("Укажите сумму больше нуля", "amount_required", "amount")

    ratio = _fee_ratio(fee_percent)
    crypto_usd = _crypto_usd(snapshot, asset)
    per_usd = Decimal("1")
    google_rate = crypto_usd

    if direction == "swap":
        receive_usd = _crypto_usd(snapshot, receive_asset)
        step = CRYPTO_STEP[asset]
        amount_send = amount.quantize(step, rounding=ROUND_DOWN)
        if amount_send <= 0:
            raise PricingError("Слишком маленькая сумма для выбранной криптовалюты", "amount_too_small", "amount")
        google_rate = crypto_usd / receive_usd
        customer_rate = google_rate * (Decimal("1") - ratio)
        amount_receive = q_crypto(amount_send * customer_rate, receive_asset, ROUND_DOWN)
        if amount_receive <= 0:
            raise PricingError("Слишком маленькая сумма для обмена", "amount_too_small", "amount")
        usd_volume = amount_send * crypto_usd
        fee_value_fiat = q_fiat(usd_volume * ratio)
        google_value_fiat = q_fiat(usd_volume)
        send_code, receive_code = asset, receive_asset
        send_decimals = CRYPTO[asset]["decimals"]
        receive_decimals = CRYPTO[receive_asset]["decimals"]
        min_send = q_crypto(D(min_usd) / crypto_usd, asset, ROUND_HALF_UP)
        max_send = q_crypto(D(max_usd) / crypto_usd, asset, ROUND_HALF_UP)
        fiat = receive_asset
    else:
        try:
            per_usd = D(snapshot["fiat"][fiat]["per_usd"])
        except (KeyError, TypeError):
            raise PricingError("Курс для выбранной пары временно недоступен", "rate_unavailable", "amount")
        if per_usd <= 0:
            raise PricingError("Курс для выбранной пары временно недоступен", "rate_unavailable", "amount")
        google_rate = crypto_usd * per_usd
        if direction == "sell":
            step = CRYPTO_STEP[asset]
            amount_send = amount.quantize(step, rounding=ROUND_DOWN)
            if amount_send <= 0:
                raise PricingError("Слишком маленькая сумма для выбранной криптовалюты", "amount_too_small", "amount")
            customer_rate = google_rate * (Decimal("1") - ratio)
            amount_receive = q_fiat(amount_send * customer_rate, ROUND_DOWN)
            usd_volume = amount_send * crypto_usd
            fee_value_fiat = q_fiat(amount_send * google_rate * ratio)
            google_value_fiat = q_fiat(amount_send * google_rate)
            send_code, receive_code = asset, fiat
            send_decimals, receive_decimals = CRYPTO[asset]["decimals"], 2
        else:
            amount_send = q_fiat(amount, ROUND_HALF_UP)
            if amount_send <= 0:
                raise PricingError("Укажите сумму больше нуля", "amount_required", "amount")
            customer_rate = google_rate / (Decimal("1") - ratio)
            amount_receive = q_crypto(amount_send / customer_rate, asset, ROUND_DOWN)
            if amount_receive <= 0:
                raise PricingError("Слишком маленькая сумма для покупки криптовалюты", "amount_too_small", "amount")
            usd_volume = amount_send / per_usd
            fee_value_fiat = q_fiat(amount_send * ratio)
            google_value_fiat = amount_send
            send_code, receive_code = fiat, asset
            send_decimals, receive_decimals = 2, CRYPTO[asset]["decimals"]
        min_send, max_send = _limits_send(direction, asset, fiat, snapshot, min_usd, max_usd)

    if usd_volume < min_usd:
        unit = CRYPTO[send_code]["decimals"] if send_code in CRYPTO else 2
        min_text = format_amount(min_send, send_code, decimals=unit)
        raise PricingError(
            f"Минимальная сумма — {min_text} (эквивалент ${_plain(min_usd)}).",
            "amount_below_min", "amount",
        )
    if usd_volume > max_usd:
        unit = CRYPTO[send_code]["decimals"] if send_code in CRYPTO else 2
        max_text = format_amount(max_send, send_code, decimals=unit)
        raise PricingError(
            f"Максимальная сумма — {max_text} (эквивалент ${_plain(max_usd)}). Для крупной сделки свяжитесь с поддержкой.",
            "amount_above_max", "amount",
        )

    return {
        "direction": direction,
        "asset": asset,
        "fiat": fiat if direction != "swap" else "",
        "receive_asset": receive_asset if direction == "swap" else "",
        "fee_percent": _plain(fee_percent),
        "fee_percent_label": format_fee_percent(fee_percent),
        "google_rate": _plain(q_rate(google_rate)),
        "customer_rate": _plain(q_rate(customer_rate)),
        "amount_send": _plain(amount_send),
        "amount_receive": _plain(amount_receive),
        "send_code": send_code,
        "receive_code": receive_code,
        "send_decimals": send_decimals,
        "receive_decimals": receive_decimals,
        "usd_volume": _plain(usd_volume.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "fee_value_fiat": _plain(fee_value_fiat),
        "google_value_fiat": _plain(google_value_fiat),
        "crypto_usd": _plain(q_rate(crypto_usd)),
        "fiat_per_usd": _plain(q_rate(per_usd)),
        "min_send": _plain(min_send),
        "max_send": _plain(max_send),
        "min_usd": _plain(min_usd),
        "max_usd": _plain(max_usd),
    }


def build_rates_payload(snapshot, fee_percent=None):
    """Публичное представление всех курсов для калькулятора и API."""
    fee_percent = D(runtime_settings.get_fee_percent() if fee_percent is None else fee_percent)
    ratio = _fee_ratio(fee_percent)
    pairs = {}
    for asset, cinfo in CRYPTO.items():
        try:
            crypto_usd = D(snapshot["crypto"][asset]["usd"])
        except (KeyError, TypeError):
            continue
        pairs[asset] = {}
        for fiat, finfo in FIATS.items():
            try:
                per_usd = D(snapshot["fiat"][fiat]["per_usd"])
            except (KeyError, TypeError):
                continue
            google = crypto_usd * per_usd
            pairs[asset][fiat] = {
                "google_rate": _plain(q_rate(google)),
                "sell_rate": _plain(q_rate(google * (Decimal("1") - ratio))),
                "buy_rate": _plain(q_rate(google / (Decimal("1") - ratio))),
            }
    swaps = {}
    for src, sinfo in CRYPTO.items():
        try:
            src_usd = D(snapshot["crypto"][src]["usd"])
        except (KeyError, TypeError):
            continue
        swaps[src] = {}
        for dst in CRYPTO:
            if dst == src:
                continue
            try:
                dst_usd = D(snapshot["crypto"][dst]["usd"])
            except (KeyError, TypeError):
                continue
            if dst_usd <= 0:
                continue
            google = src_usd / dst_usd
            swaps[src][dst] = {
                "google_rate": _plain(q_rate(google)),
                "swap_rate": _plain(q_rate(google * (Decimal("1") - ratio))),
            }
    return {
        "updated_at": snapshot.get("updated_at", ""),
        "fetched_ts": snapshot.get("fetched_ts", 0),
        "fee_percent": _plain(fee_percent),
        "fee_percent_label": format_fee_percent(fee_percent),
        "source": snapshot.get("source", {}),
        "stale": bool(snapshot.get("stale", False)),
        # Важно: метаданные актива берём по его коду, а не из переменной внешнего цикла.
        "crypto": {
            asset: {
                "usd": _plain(D(info["usd"])),
                "source": info.get("source", "unknown"),
                "via": info.get("via", ""),
                "name": CRYPTO[asset]["name"],
                "symbol": CRYPTO[asset]["symbol"],
                "color": CRYPTO[asset]["color"],
                "decimals": CRYPTO[asset]["decimals"],
                "networks": [
                    {"code": net, "label": CRYPTO[asset]["network_labels"][net]}
                    for net in CRYPTO[asset]["networks"]
                ],
            }
            for asset, info in snapshot.get("crypto", {}).items() if asset in CRYPTO
        },
        "fiats": {
            fiat: {
                "per_usd": _plain(D(info["per_usd"])),
                "usd": _plain(Decimal("1") / D(info["per_usd"])) if D(info["per_usd"]) > 0 else "0",
                "source": info.get("source", "unknown"),
                "via": info.get("via", ""),
                "name": FIATS[fiat]["name"],
                "symbol": FIATS[fiat]["symbol"],
                "country": FIATS[fiat]["country"],
            }
            for fiat, info in snapshot.get("fiat", {}).items() if fiat in FIATS
        },
        "pairs": pairs,
        "swaps": swaps,
        "limits": {
            "min_usd": _plain(D(runtime_settings.get_min_order_usd())),
            "max_usd": _plain(D(runtime_settings.get_max_order_usd())),
        },
    }


def format_fee_percent(value):
    text = f"{D(value):.4f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def fmt_decimal(value, decimals=2, grouping=True, comma=True, trim=False, min_decimals=None):
    """Форматирует число с запятой и (опционально) неразрывными пробелами."""
    try:
        dec = D(value)
    except PricingError:
        return str(value)
    places = Decimal(1).scaleb(-int(decimals))
    dec = dec.quantize(places, rounding=ROUND_HALF_UP)
    text = format(dec, "f")
    negative = text.startswith("-")
    if negative:
        text = text[1:]
    whole, _, frac = text.partition(".")
    if trim and frac:
        frac = frac.rstrip("0")
        if min_decimals is not None and len(frac) < min_decimals:
            frac = frac.ljust(min_decimals, "0")
        if not frac:
            text = whole
        else:
            text = whole + "." + frac
    else:
        text = whole + ("." + frac if frac else "")
    if grouping:
        whole_fmt = f"{int(whole):,}".replace(",", "\u00a0")
        if "." in text:
            text = whole_fmt + "." + frac
        else:
            text = whole_fmt
    if comma:
        text = text.replace(".", ",")
    return ("−" if negative and text != "0" else "") + text


def format_amount(value, code, decimals=None, trim=True, min_decimals=None, grouping=True):
    """Сумма с кодом валюты: «7 260,36 ₽» или «100 USDT»."""
    if code in CRYPTO:
        dec = CRYPTO[code]["decimals"] if decimals is None else decimals
        return f"{fmt_decimal(value, dec, grouping=grouping, trim=trim, min_decimals=min_decimals)} {code}"
    if code in FIATS:
        dec = 2 if decimals is None else decimals
        return f"{fmt_decimal(value, dec, grouping=grouping, trim=trim, min_decimals=min_decimals)} {FIATS[code]['symbol']}"
    return f"{fmt_decimal(value, 2, grouping=grouping)} {code}"


def format_rate(value, asset, fiat, decimals=4):
    try:
        dec = D(value)
    except PricingError:
        dec = Decimal("0")
    places = decimals
    if fiat not in FIATS:
        places = max(int(decimals or 4), 8)
    text = fmt_decimal(dec, places, grouping=False, trim=True, min_decimals=2)
    if fiat in FIATS:
        return f"1 {asset} = {text} {FIATS[fiat]['symbol']}"
    return f"1 {asset} = {text} {fiat}"


def format_plain(value, decimals=2, trim=True, grouping=False):
    """Обычная строка для Telegram/логов (с запятой, без NBSP)."""
    return fmt_decimal(value, decimals, grouping=grouping, trim=trim).replace("\u00a0", " ")
