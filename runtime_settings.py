# -*- coding: utf-8 -*-
"""Настройки, которые администратор меняет из админки: спред (маржа) и лимиты заявок.

Хранятся в таблице settings и имеют приоритет над значениями из config/.env.
Если настройка в админке не задана (или сброшена), используется значение из окружения.
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import config
import database

KEYS = ("fee_percent", "min_order_usd", "max_order_usd")
FEE_MIN = Decimal("0")
FEE_MAX = Decimal("50")
LIMIT_MIN = Decimal("1")
LIMIT_MAX = Decimal("100000000")
CENT = Decimal("0.01")


def _plain(value):
    text = format(Decimal(value), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def parse_number(raw):
    if raw is None:
        return None
    text = str(raw).strip().replace(",", ".").replace("\u00a0", "").replace(" ", "")
    if not text:
        return None
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def _raw(key):
    try:
        return database.get_setting(key, None)
    except Exception:  # noqa: BLE001 — БД может быть ещё не инициализирована
        return None


def get_fee_percent():
    value = parse_number(_raw("fee_percent"))
    if value is not None and FEE_MIN <= value <= FEE_MAX:
        return value
    return Decimal(config.FEE_PERCENT)


def get_min_order_usd():
    value = parse_number(_raw("min_order_usd"))
    if value is not None and LIMIT_MIN <= value <= LIMIT_MAX:
        return value
    return Decimal(config.MIN_ORDER_USD)


def get_max_order_usd():
    value = parse_number(_raw("max_order_usd"))
    if value is not None and LIMIT_MIN <= value <= LIMIT_MAX:
        return value
    return Decimal(config.MAX_ORDER_USD)


def get_all():
    fee = get_fee_percent()
    min_usd = get_min_order_usd()
    max_usd = get_max_order_usd()
    if max_usd <= min_usd:
        min_usd = Decimal(config.MIN_ORDER_USD)
        max_usd = Decimal(config.MAX_ORDER_USD)
    return {
        "fee_percent": fee,
        "min_order_usd": min_usd,
        "max_order_usd": max_usd,
        "fee_percent_plain": _plain(fee),
        "min_order_plain": _plain(min_usd),
        "max_order_plain": _plain(max_usd),
        "is_custom": any(_raw(key) is not None for key in KEYS),
    }


def set_all(fee_raw, min_raw, max_raw):
    """Проверяет и сохраняет настройки. Возвращает dict или выбрасывает ValueError."""
    fee = parse_number(fee_raw)
    min_usd = parse_number(min_raw)
    max_usd = parse_number(max_raw)
    errors = []
    if fee is None or not (FEE_MIN <= fee <= FEE_MAX):
        errors.append("Спред должен быть числом от 0 до 50%.")
    if min_usd is None or min_usd < LIMIT_MIN or min_usd > LIMIT_MAX:
        errors.append("Минимальная сумма должна быть числом не меньше $1.")
    if max_usd is None or max_usd < LIMIT_MIN or max_usd > LIMIT_MAX:
        errors.append("Максимальная сумма указана неверно.")
    if min_usd is not None and max_usd is not None and max_usd <= min_usd:
        errors.append("Максимальная сумма должна быть больше минимальной.")
    if errors:
        raise ValueError(" ".join(errors))
    fee = fee.quantize(CENT, rounding=ROUND_HALF_UP)
    min_usd = min_usd.quantize(CENT, rounding=ROUND_HALF_UP)
    max_usd = max_usd.quantize(CENT, rounding=ROUND_HALF_UP)
    with database.db_session() as conn:
        database.set_setting("fee_percent", _plain(fee), conn=conn)
        database.set_setting("min_order_usd", _plain(min_usd), conn=conn)
        database.set_setting("max_order_usd", _plain(max_usd), conn=conn)
    return get_all()


def reset_all():
    with database.db_session() as conn:
        conn.execute(
            "DELETE FROM settings WHERE key IN ('fee_percent', 'min_order_usd', 'max_order_usd')"
        )
    return get_all()
