# -*- coding: utf-8 -*-
"""CSRF, авторизация администратора и проверка Telegram WebApp initData."""

import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import defaultdict
from functools import wraps
from urllib.parse import parse_qsl, urlsplit

from flask import current_app, g, jsonify, redirect, request, session, url_for

import config


class TelegramAuthError(ValueError):
    pass


# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------

def get_csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf(token):
    expected = session.get("_csrf_token") or ""
    return bool(token and expected and hmac.compare_digest(str(token), str(expected)))


def is_admin():
    admin_id = session.get("admin_id")
    nonce = session.get("admin_nonce")
    if not admin_id or not nonce:
        return False
    # Серверная проверка сессии: старые cookie перестают работать после выхода,
    # смены пароля или нового входа администратора.
    try:
        import database
        expected = str(database.get_setting("admin_session_nonce", "") or "")
    except Exception:  # noqa: BLE001
        return False
    return bool(expected) and hmac.compare_digest(str(nonce), expected)


def safe_next_url(target):
    if not target:
        return ""
    target = str(target).strip()
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc:
        return ""
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return ""
    return target


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_admin():
            if request.path.startswith("/api/"):
                return jsonify(ok=False, error={"code": "admin_required", "message": "Требуется вход администратора."}), 401
            next_url = request.full_path if request.method == "GET" else "/admin"
            return redirect(url_for("admin_login", next=next_url.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


# ---------------------------------------------------------------------------
# Ограничение попыток входа
# ---------------------------------------------------------------------------

_login_attempts = defaultdict(list)
_login_lock = threading.Lock()


_ATTEMPTS_MAX_KEYS = 4096


def _prune_attempts_locked(now, window=600):
    """Не даём словарю попыток расти бесконечно при переборе случайных логинов/IP."""
    if len(_login_attempts) <= _ATTEMPTS_MAX_KEYS:
        return
    for key in list(_login_attempts.keys()):
        fresh = [t for t in _login_attempts[key] if now - t < window]
        if fresh:
            _login_attempts[key] = fresh
        else:
            _login_attempts.pop(key, None)
    overflow = len(_login_attempts) - _ATTEMPTS_MAX_KEYS
    if overflow > 0:
        for key in list(_login_attempts.keys())[:overflow]:
            _login_attempts.pop(key, None)


def login_rate_limited(key, limit=8, window=600):
    now = time.time()
    with _login_lock:
        attempts = [t for t in _login_attempts.get(key, []) if now - t < window]
        if attempts:
            _login_attempts[key] = attempts
        else:
            _login_attempts.pop(key, None)
        return len(attempts) >= limit


def record_login_failure(key, window=600):
    now = time.time()
    with _login_lock:
        attempts = [t for t in _login_attempts.get(key, []) if now - t < window]
        attempts.append(now)
        _login_attempts[key] = attempts
        _prune_attempts_locked(now, window)


def reset_login_failures(key):
    with _login_lock:
        _login_attempts.pop(key, None)


def action_rate_limited(key, limit, window):
    """Счётчик действий (заявки, сообщения поддержки): True, если лимит уже исчерпан."""
    now = time.time()
    with _login_lock:
        attempts = [t for t in _login_attempts.get(key, []) if now - t < window]
        if len(attempts) >= limit:
            _login_attempts[key] = attempts
            return True
        attempts.append(now)
        _login_attempts[key] = attempts
        _prune_attempts_locked(now, max(window, 600))
        return False


# ---------------------------------------------------------------------------
# Telegram WebApp initData
# ---------------------------------------------------------------------------

def verify_telegram_init_data(init_data, bot_token, max_age=86400, now=None):
    """Проверяет подпись initData по алгоритму Telegram Web Apps."""
    if not init_data or not bot_token:
        raise TelegramAuthError("Telegram initData отсутствует или бот не настроен.")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    except ValueError:
        raise TelegramAuthError("Некорректная строка initData.")
    data = {}
    for key, value in pairs:
        data[key] = value
    received_hash = data.pop("hash", "")
    if not received_hash:
        raise TelegramAuthError("В initData отсутствует подпись.")
    data_check_string = "\n".join(f"{key}={data[key]}" for key in sorted(data.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calculated = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calculated, received_hash):
        raise TelegramAuthError("Подпись Telegram initData недействительна.")
    try:
        auth_date = int(data.get("auth_date", "0"))
    except (TypeError, ValueError):
        auth_date = 0
    if auth_date <= 0:
        raise TelegramAuthError("В initData нет корректного auth_date.")
    now_ts = time.time() if now is None else float(now)
    if now_ts - auth_date > max_age:
        raise TelegramAuthError("Сессия Telegram устарела. Переоткройте Mini App.")
    if auth_date > now_ts + 300:
        raise TelegramAuthError("Некорректное время авторизации Telegram.")
    try:
        user = json.loads(data.get("user", "{}"))
    except (TypeError, ValueError):
        raise TelegramAuthError("Не удалось прочитать данные пользователя Telegram.")
    if not isinstance(user, dict) or not user.get("id"):
        raise TelegramAuthError("В initData нет пользователя Telegram.")
    return {
        "user": user,
        "auth_date": auth_date,
        "query_id": data.get("query_id", ""),
        "start_param": data.get("start_param") or data.get("startapp") or "",
    }


def _bot_token():
    return current_app.config.get("BOT_TOKEN") or config.BOT_TOKEN


def optional_telegram_user():
    """Возвращает пользователя Telegram, если передан корректный initData, иначе None."""
    if "tg_user" in g:
        return g.tg_user
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    g.tg_user = None
    if not init_data:
        return None
    try:
        payload = verify_telegram_init_data(init_data, _bot_token(),
                                            max_age=current_app.config.get("TG_INIT_MAX_AGE", 86400))
    except TelegramAuthError:
        return None
    user = payload["user"]
    g.tg_user = user
    g.tg_start_param = payload.get("start_param", "")
    return user


def require_telegram_user():
    user = optional_telegram_user()
    if not user:
        raise TelegramAuthError("Требуется корректная авторизация Telegram Mini App.")
    return user


def client_ip():
    remote = (request.remote_addr or "").strip()[:64]
    # За Waitress с trusted_proxy реальный IP клиента уже в remote_addr.
    # Если remote — публичный адрес, доверяем ему и не даём подменить IP через X-Forwarded-For.
    try:
        import ipaddress
        addr = ipaddress.ip_address(remote)
        if not (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved):
            return remote
    except ValueError:
        pass
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        # Берём ближайший к серверу адрес (его добавляет доверенный прокси), а не присланный клиентом.
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1][:64]
    return remote
