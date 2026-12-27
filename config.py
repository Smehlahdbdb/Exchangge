# -*- coding: utf-8 -*-
"""Конфигурация ShadowEchange. Секреты и параметры читаются из окружения / .env."""

import os
import re
import secrets
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

BASE_DIR = Path(__file__).resolve().parent


def resolve_instance_dir(raw, base_dir=None):
    """Пустое значение SHADOW_INSTANCE_DIR (как в .env.example) означает ./instance, а не текущий каталог."""
    value = str(raw or "").strip()
    if value:
        return Path(value).expanduser().resolve()
    return (Path(base_dir) if base_dir else BASE_DIR) / "instance"


def _writable_dir(path):
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return path
    except OSError:
        return None


def resolve_writable_instance_dir(raw, base_dir=None):
    preferred = resolve_instance_dir(raw, base_dir=base_dir)
    ready = _writable_dir(preferred)
    if ready:
        return ready
    for fallback in (Path("/data"), Path("/tmp/shadowechange")):
        ready = _writable_dir(fallback)
        if ready:
            return ready
    return preferred


INSTANCE_DIR = resolve_writable_instance_dir(os.environ.get("SHADOW_INSTANCE_DIR"))


def load_env_file(path=None):
    """Минимальный загрузчик .env без внешних зависимостей."""
    path = Path(path) if path else BASE_DIR / ".env"
    if not path.exists():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


load_env_file()


def env_str(name, default=""):
    value = os.environ.get(name)
    return default if value is None or value == "" else value


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on", "да")


def env_int(name, default, minimum=None, maximum=None):
    try:
        value = int(str(os.environ.get(name, default)).strip())
    except (TypeError, ValueError):
        value = int(default)
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def _fee_from_env():
    raw = os.environ.get("FEE_PERCENT", "5")
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError):
        value = Decimal("5")
    if value < 0 or value > 50:
        value = Decimal("5")
    return value


def clean_app_name(value, default="SilentSink Swap"):
    name = " ".join(str(value or "").split()).strip()
    return name[:64] or default


def split_brand_name(name):
    """Делит название на две части для двухцветного логотипа: ShadowEchange -> Shadow + Echange.

    Границы — пробел, CamelCase-переход («NovaSwap» -> Nova / Swap) или дефис
    («Nova-Exchange» -> Nova / Exchange); выбирается ближайшая к середине названия.
    """
    name = clean_app_name(name)
    if name.lower() == "shadowechange":
        return name[:6], name[6:]
    # Сначала границы по пробелу/дефису (SilentSink Swap -> SilentSink / Swap, Nova-Exchange -> Nova / Exchange),
    # и только если их нет — CamelCase (NovaSwap -> Nova / Swap).
    word_candidates = []
    for match in re.finditer(r"\s+", name):
        word_candidates.append((match.start(), match.end()))
    for match in re.finditer(r"(?<=[^-])-(?=[^-])", name):
        word_candidates.append((match.start(), match.end()))
    camel_candidates = [(m.start(), m.start()) for m in re.finditer(r"(?<=[a-zа-яё0-9])(?=[A-ZА-ЯЁ])", name)]
    candidates = word_candidates or camel_candidates
    if not candidates:
        return name, ""
    middle = len(name) / 2
    start, end = min(candidates, key=lambda pair: abs((pair[0] + pair[1]) / 2 - middle))
    first = clean_app_name(name[:start], "")
    second = clean_app_name(name[end:], "")
    if first and second:
        return first, second
    return name, ""


def order_prefix(name=None):
    """Префикс номера заявки из названия: ShadowEchange -> SE, SilentSink Swap -> SS."""
    main, accent = split_brand_name(clean_app_name(name or APP_NAME))
    letters = (main[:1] + accent[:1]).upper() if accent else main[:2].upper()
    if len(letters) != 2 or not letters.isalnum():
        return "SE"
    return letters


def plural_ru(number, forms=("минута", "минуты", "минут")):
    n = abs(int(number)) % 100
    if 11 <= n <= 14:
        return forms[2]
    n %= 10
    if n == 1:
        return forms[0]
    if 2 <= n <= 4:
        return forms[1]
    return forms[2]


def minutes_label(number):
    """21 -> «21 минуту», 15 -> «15 минут» (для фраз «зафиксирован на ...»)."""
    return f"{int(number)} {plural_ru(number, ('минуту', 'минуты', 'минут'))}"


APP_NAME = clean_app_name(env_str("APP_NAME", "SilentSink Swap"))
TERMS_VERSION = env_str("TERMS_VERSION", "2026-12-26")

# Внутренняя маржа уже включена в отображаемый курс.
FEE_PERCENT = _fee_from_env()

QUOTE_TTL_MINUTES = env_int("QUOTE_TTL_MINUTES", 15, minimum=5, maximum=240)
MIN_ORDER_USD = Decimal(env_str("MIN_ORDER_USD", "20"))
MAX_ORDER_USD = Decimal(env_str("MAX_ORDER_USD", "50000"))

RATE_TTL_SECONDS = env_int("RATE_TTL_SECONDS", 180, minimum=60, maximum=3600)
RATE_RETRY_AFTER_SECONDS = env_int("RATE_RETRY_AFTER_SECONDS", 60, minimum=10, maximum=1800)
RATE_HTTP_TIMEOUT = env_int("RATE_HTTP_TIMEOUT", 18, minimum=5, maximum=60)

SERPAPI_KEY = env_str("SERPAPI_KEY", "")
GOOGLE_DIRECT_ENABLED = env_bool("GOOGLE_DIRECT_ENABLED", True)
GOOGLE_JINA_ENABLED = env_bool("GOOGLE_JINA_ENABLED", True)
RATE_FALLBACK_ENABLED = env_bool("RATE_FALLBACK_ENABLED", True)

DEFAULT_ADMIN_LOGIN = env_str("ADMIN_LOGIN", "admin")
DEFAULT_ADMIN_PASSWORD = env_str("ADMIN_PASSWORD", "shadow-admin")

BOT_TOKEN = env_str("BOT_TOKEN", "")
BOT_USERNAME = env_str("BOT_USERNAME", "").lstrip("@")
ADMIN_TELEGRAM_ID = env_str("ADMIN_TELEGRAM_ID", "")
WEBAPP_URL = env_str("WEBAPP_URL", "").rstrip("/")
APP_BASE_URL = env_str("APP_BASE_URL", "").rstrip("/")
SUPPORT_EMAIL = env_str("SUPPORT_EMAIL", "")
SUPPORT_TELEGRAM = env_str("SUPPORT_TELEGRAM", "")
OPERATOR_NAME = env_str("OPERATOR_NAME", APP_NAME).strip() or APP_NAME
COOKIE_SECURE = env_bool("COOKIE_SECURE", False)
MAX_RECEIPT_MB = env_int("MAX_RECEIPT_MB", 5, minimum=1, maximum=15)

# Закрытый доступ: сайт и API только для Telegram Mini App и/или по паролю.
PRIVATE_SITE = env_bool("PRIVATE_SITE", False)
ACCESS_PASSWORD = env_str("ACCESS_PASSWORD", "")

# Валюта по умолчанию по IP: KZ -> KZT, KG -> KGS, остальные (Россия, Европа, VPN, неизвестные) -> RUB.
GEO_DEFAULT_FIAT = env_bool("GEO_DEFAULT_FIAT", True)
GEOIP_LOOKUP_URL = env_str("GEOIP_LOOKUP_URL", "https://ipwho.is/{ip}")
GEOIP_TIMEOUT = env_int("GEOIP_TIMEOUT", 2, minimum=1, maximum=10)


def get_or_create_secret_key(instance_dir=None):
    """Возвращает SECRET_KEY из окружения либо стабильный локальный ключ."""
    env_key = env_str("SECRET_KEY", "")
    if env_key:
        return env_key
    directory = Path(instance_dir) if instance_dir else INSTANCE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    key_path = directory / "secret.key"
    try:
        if key_path.exists():
            value = key_path.read_text(encoding="utf-8").strip()
            if value:
                return value
        value = secrets.token_urlsafe(48)
        key_path.write_text(value, encoding="utf-8")
        return value
    except OSError:
        return secrets.token_urlsafe(48)


def _clean_url(value, schemes=("http", "https"), allow_local=False):
    """Строгая проверка URL для Telegram-кнопок: без пробелов, кириллицы, масок и битых хостов.

    Возвращает нормализованный URL (без хвостового слэша) или пустую строку.
    allow_local=True разрешает localhost/127.0.0.1 для локальных ссылок в тексте уведомлений.
    """
    raw = str(value or "").strip().strip('"').strip("'").strip()
    if not raw:
        return ""
    # Telegram принимает только обычные ASCII-URL; отсекаем маски «••••», кириллицу, пробелы и управляющие символы.
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in raw):
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if parts.scheme.lower() not in schemes:
        return ""
    if parts.username or parts.password:
        return ""
    host = parts.hostname or ""
    if not host:
        return ""
    if allow_local and host in ("localhost", "127.0.0.1", "::1"):
        pass
    else:
        if "." not in host or host.startswith(".") or host.endswith(".") or ".." in host:
            return ""
        labels = host.rstrip(".").split(".")
        if len(labels) < 2:
            return ""
        for label in labels:
            if not re.match(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", label, re.IGNORECASE):
                return ""
    try:
        port = parts.port
    except ValueError:
        return ""
    if port is not None and not (0 < port < 65536):
        return ""
    if parts.path and not parts.path.startswith("/"):
        return ""
    # Проверяем, что путь/query не содержат пробелов и запрещённых символов
    if any(ch in raw for ch in " \t\r\n\\"):
        return ""
    return raw.rstrip("/")


def clean_https_url(value):
    return _clean_url(value, ("https",))


def clean_http_url(value, allow_local=False):
    return _clean_url(value, ("http", "https"), allow_local=allow_local)


def optional_base_url(value):
    return clean_http_url(value)
