# -*- coding: utf-8 -*-
"""ShadowEchange — веб-сайт, API и Telegram Mini App (Flask)."""

import hmac
import json
import logging
import secrets
import mimetypes
import os
import re
import time
from datetime import timedelta, timezone
from pathlib import Path

from flask import (
    Flask, abort, flash, jsonify, redirect, render_template, request, send_file,
    session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

import config
import database
import geo
import notifications
import orders
import pricing
import rates
import runtime_settings
import security
import support
from constants import (
    CRYPTO, DIRECTIONS, FIATS, NETWORKS, POPULAR_PAIRS, STATUSES, STATUS_GROUPS,
    TX_HINTS, WALLET_HINTS, banks_for, format_fee_percent,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("shadowechange")

TERMINAL = ("completed", "rejected", "cancelled")


def create_app(test_config=None):
    test_config = dict(test_config or {})
    app = Flask(__name__)

    explicit_instance = test_config.get("INSTANCE_DIR")
    explicit_db = test_config.get("DATABASE")
    if explicit_db and not explicit_instance:
        explicit_instance = str(Path(explicit_db).parent)
    instance_dir = explicit_instance or str(config.INSTANCE_DIR)
    database.configure(db_path=explicit_db, instance_dir=instance_dir)

    app.config.update(
        SECRET_KEY=test_config.get("SECRET_KEY") or config.get_or_create_secret_key(instance_dir),
        DATABASE=database.get_db_path(),
        INSTANCE_DIR=instance_dir,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=config.COOKIE_SECURE,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        MAX_CONTENT_LENGTH=(config.MAX_RECEIPT_MB + 2) * 1024 * 1024,
        ADMIN_LOGIN=config.DEFAULT_ADMIN_LOGIN,
        ADMIN_PASSWORD=config.DEFAULT_ADMIN_PASSWORD,
        BOT_TOKEN=config.BOT_TOKEN,
        BOT_USERNAME=config.BOT_USERNAME,
        WEBAPP_URL=config.WEBAPP_URL,
        APP_BASE_URL=config.APP_BASE_URL,
        SUPPORT_EMAIL=config.SUPPORT_EMAIL,
        SUPPORT_TELEGRAM=config.SUPPORT_TELEGRAM,
        OPERATOR_NAME=config.OPERATOR_NAME,
        QUOTE_TTL_MINUTES=config.QUOTE_TTL_MINUTES,
        PRIVATE_SITE=config.PRIVATE_SITE,
        ACCESS_PASSWORD=config.ACCESS_PASSWORD,
        TG_INIT_MAX_AGE=86400,
        TESTING=False,
    )
    app.config.update(test_config)

    database.init_db(app.config["ADMIN_LOGIN"], app.config["ADMIN_PASSWORD"])

    rate_service = app.config.get("RATE_SERVICE")
    if rate_service is None:
        if app.config.get("TESTING"):
            rate_service = rates.StaticRateService(rates.snapshot_from_rates(
                {code: item for code, item in rates.EMERGENCY_FIAT_PER_USD.items()},
                rates.EMERGENCY_CRYPTO_USD, source="fallback", via="test",
            ))
        else:
            rate_service = rates.RateService(cache_path=Path(instance_dir) / "rates_cache.json")
            rate_service.bootstrap(background=True)
    app.extensions["rate_service"] = rate_service
    app.extensions["started_ts"] = time.time()

    # ------------------------------------------------------------------
    # Вспомогательные функции
    # ------------------------------------------------------------------
    def svc():
        return app.extensions["rate_service"]

    def snapshot():
        return svc().get_snapshot()

    def base_url():
        return notifications.get_base_url(request.url_root)

    def site_config():
        bot_username = (app.config.get("BOT_USERNAME") or "").lstrip("@")
        support_tg = (app.config.get("SUPPORT_TELEGRAM") or "").strip()
        if support_tg and not support_tg.startswith("@"):
            support_tg = "@" + support_tg
        webapp_url = (app.config.get("WEBAPP_URL") or "").rstrip("/")
        pricing_cfg = runtime_settings.get_all()
        fee_percent = pricing_cfg["fee_percent"]
        app_name = config.clean_app_name(config.APP_NAME)
        brand_main, brand_accent = config.split_brand_name(app_name)
        # Если название состоит из нескольких слов, сохраняем пробел между частями логотипа:
        # «SilentSink Swap» -> SilentSink + « Swap», «Nova Exchange» -> Nova + « Exchange».
        if brand_accent and brand_main:
            idx = app_name.find(brand_accent, len(brand_main))
            if idx > 0 and app_name[idx - 1].isspace():
                brand_accent = " " + brand_accent
        return {
            "app_name": app_name,
            "brand_main": brand_main,
            "brand_accent": brand_accent,
            "operator_name": app.config.get("OPERATOR_NAME") or app_name,
            "bot_username": bot_username,
            "bot_url": f"https://t.me/{bot_username}" if bot_username else "",
            "support_telegram": support_tg,
            "support_telegram_url": f"https://t.me/{support_tg.lstrip('@')}" if support_tg else "",
            "support_email": app.config.get("SUPPORT_EMAIL") or "",
            "webapp_url": webapp_url,
            "public_url": (app.config.get("APP_BASE_URL") or webapp_url or "").rstrip("/"),
            "fee_percent": format_fee_percent(fee_percent),
            "fee_percent_plain": pricing._plain(fee_percent),
            "quote_ttl": config.QUOTE_TTL_MINUTES,
            "quote_ttl_label": config.minutes_label(config.QUOTE_TTL_MINUTES),
            "terms_version": config.TERMS_VERSION,
            "min_usd": pricing._plain(pricing_cfg["min_order_usd"]),
            "max_usd": pricing._plain(pricing_cfg["max_order_usd"]),
            "max_receipt_mb": config.MAX_RECEIPT_MB,
            "private_site": bool(app.config.get("PRIVATE_SITE")),
        }

    def public_config():
        snap = snapshot()
        return {
            "csrfToken": security.get_csrf_token(),
            "site": site_config(),
            "fiats": {
                code: {"name": info["name"], "symbol": info["symbol"],
                       "country": info["country"], "banks": info["banks"]}
                for code, info in FIATS.items()
            },
            "crypto": {
                asset: {"name": info["name"], "symbol": info["symbol"], "color": info["color"],
                        "decimals": info["decimals"],
                        "networks": [{"code": n, "label": info["network_labels"][n]} for n in info["networks"]]}
                for asset, info in CRYPTO.items()
            },
            "networks": {
                key: {"key": key, "asset": info["asset"], "network": info["network"],
                      "label": info["label"], "short": info["short"]}
                for key, info in NETWORKS.items()
            },
            "walletHints": WALLET_HINTS,
            "txHints": TX_HINTS,
            "rates": _public_rates(snap),
        }

    def _public_rates(snap):
        payload = pricing.build_rates_payload(snap, runtime_settings.get_fee_percent())
        payload["source"] = {
            "label": "Курс сервиса",
            "updated_at": payload.get("updated_at") or snap.get("updated_at") or "",
        }
        for pairs in (payload.get("pairs") or {}).values():
            for item in pairs.values():
                item.pop("google_rate", None)
        for pairs in (payload.get("swaps") or {}).values():
            for item in pairs.values():
                item.pop("google_rate", None)
        payload.pop("fee_percent", None)
        payload.pop("fee_percent_label", None)
        return payload

    def remember_token(token):
        tokens = list(session.get("my_orders") or [])
        if token in tokens:
            tokens.remove(token)
        tokens.append(token)
        session["my_orders"] = tokens[-30:]
        session.modified = True

    def request_data():
        if request.is_json:
            return request.get_json(silent=True) or {}
        return request.form.to_dict()

    def api_error(error):
        payload = {"ok": False, "error": {"code": error.code, "message": error.message}}
        if error.field:
            payload["error"]["field"] = error.field
        return jsonify(payload), error.status_code

    # ------------------------------------------------------------------
    # Закрытый доступ (PRIVATE_SITE): Telegram Mini App и/или пароль
    # ------------------------------------------------------------------
    def site_access_granted():
        if security.is_admin():
            return True
        if session.get("site_access") in ("telegram", "password"):
            return True
        return bool(security.optional_telegram_user())

    def private_allowed():
        endpoint = request.endpoint or ""
        if endpoint in ("static", "healthz", "unlock", "api_webapp_access"):
            return True
        path = request.path
        if path.startswith("/admin"):
            return True
        if path.startswith("/api/webapp/"):
            return True
        # Ссылки на заявки — это capability URL с секретным токеном.
        if path.startswith("/order/") and path != "/order/new":
            return True
        if path.startswith("/api/orders/") and path != "/api/orders/":
            return True
        # HTML-страницы открываются сразу, без заглушки «Проверяем доступ»:
        # в Telegram Web (iframe) cookie сессии может блокироваться, поэтому
        # доступ к данным закрывается на уровне API через подписанный initData.
        if request.method in ("GET", "HEAD") and not path.startswith("/api/"):
            return True
        return False

    def private_denied():
        if request.path.startswith("/api/") or request.is_json:
            return jsonify(ok=False, error={"code": "access_denied", "message": "Доступ ограничен."}), 401
        if request.method == "GET":
            next_url = request.path
            if request.query_string:
                next_url += "?" + request.query_string.decode("utf-8", "ignore")
            return render_template(
                "access_gate.html",
                next_url=next_url,
                password_enabled=bool(app.config.get("ACCESS_PASSWORD")),
                error="",
            )
        abort(403)

    # ------------------------------------------------------------------
    # Хуки и фильтры
    # ------------------------------------------------------------------
    @app.before_request
    def before_request():
        if request.endpoint == "static":
            return None
        if app.config.get("PRIVATE_SITE") and not private_allowed() and not site_access_granted():
            return private_denied()
        security.get_csrf_token()
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            # Mini App авторизуется подписанным initData, а не cookie-сессией.
            if request.path.startswith("/api/webapp/"):
                return None
            if request.headers.get("X-Telegram-Init-Data") and security.optional_telegram_user():
                return None
            token = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
            if not security.validate_csrf(token):
                abort(400, description="CSRF-токен отсутствует или устарел. Обновите страницу и повторите действие.")
        return None

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.path.startswith(("/api/", "/admin", "/order/", "/orders")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.context_processor
    def inject_globals():
        return {
            "site": site_config(),
            "shadow_config": public_config(),
            "FIATS": FIATS,
            "CRYPTO": CRYPTO,
            "NETWORKS": NETWORKS,
            "DIRECTIONS": DIRECTIONS,
            "POPULAR_PAIRS": POPULAR_PAIRS,
            "STATUSES": STATUSES,
            "STATUS_GROUPS": STATUS_GROUPS,
            "banks_for": banks_for,
            "csrf_token": security.get_csrf_token(),
            "current_year": 2026,
        }

    @app.template_filter("amount")
    def amount_filter(value, code, **kwargs):
        return pricing.format_amount(value, code, **kwargs)

    @app.template_filter("num")
    def num_filter(value, decimals=2, **kwargs):
        return pricing.fmt_decimal(value, decimals, **kwargs)

    @app.template_filter("plain")
    def plain_filter(value, decimals=2, **kwargs):
        return pricing.format_plain(value, decimals, **kwargs)

    @app.template_filter("dt")
    def dt_filter(value):
        text = database.format_local(value, 3)
        return text or "—"

    @app.template_filter("dateonly")
    def dateonly_filter(value):
        dt = database.parse_iso(value)
        if dt is None:
            return database.format_local(value, 3)[:10]
        return dt.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m.%Y")

    @app.template_filter("status_label")
    def status_label_filter(status):
        return STATUSES.get(status, {}).get("label", status)

    @app.template_filter("status_short")
    def status_short_filter(status):
        return STATUSES.get(status, {}).get("short", status)

    @app.template_filter("status_tone")
    def status_tone_filter(status):
        return STATUSES.get(status, {}).get("tone", "muted")

    @app.template_filter("initials")
    def initials_filter(name):
        parts = [p for p in str(name or "").split() if p]
        return "".join(p[0].upper() for p in parts[:2]) or "SE"

    # ------------------------------------------------------------------
    # Публичные страницы
    # ------------------------------------------------------------------
    @app.route("/mini")
    def mini_app():
        return index()

    def _order_prefill(default_direction="swap"):
        args = request.args
        direction = args.get("direction") if args.get("direction") in DIRECTIONS else default_direction
        asset = (args.get("asset") or "USDT").upper()
        if asset not in CRYPTO:
            asset = "USDT"
        raw_fiat = (args.get("fiat") or "").upper()
        fiat = raw_fiat
        if fiat and fiat not in FIATS:
            fiat = ""
        if not raw_fiat:
            fiat = geo.default_fiat_for_request()
        network = args.get("network") or CRYPTO[asset]["networks"][0]
        if network not in CRYPTO[asset]["networks"]:
            network = CRYPTO[asset]["networks"][0]
        receive_asset = (args.get("receive_asset") or "BTC").upper()
        if receive_asset not in CRYPTO or receive_asset == asset:
            receive_asset = "BTC" if asset != "BTC" else "ETH"
        receive_network = args.get("receive_network") or CRYPTO[receive_asset]["networks"][0]
        if receive_network not in CRYPTO[receive_asset]["networks"]:
            receive_network = CRYPTO[receive_asset]["networks"][0]
        default_amount = "100" if direction != "buy" else "10000"
        amount = args.get("amount") or default_amount
        try:
            amount = pricing._plain(pricing.D(amount))
        except pricing.PricingError:
            amount = default_amount
        return {
            "direction": direction, "asset": asset, "fiat": fiat, "network": network,
            "receive_asset": receive_asset, "receive_network": receive_network, "amount": amount,
        }

    @app.route("/")
    def index():
        return render_template("order_new.html", prefill=_order_prefill(), active_page="home", compact=True)

    @app.route("/order/new")
    def order_new():
        prefill = _order_prefill(default_direction="sell")
        if prefill["direction"] != "swap" and not prefill["fiat"]:
            return redirect(url_for("index"))
        return render_template("order_new.html", prefill=prefill, active_page="order", compact=False)

    @app.route("/order/<token>")
    def order_detail(token):
        order = orders.get_order_by_token(token)
        if not order:
            abort(404)
        remember_token(token)
        view = orders.public_order_with_events(order)
        base = base_url()
        tg_link = ""
        if app.config.get("BOT_USERNAME"):
            tg_link = f"https://t.me/{app.config['BOT_USERNAME'].lstrip('@')}?start=ord_{token}"
        return render_template(
            "order_detail.html", order=view, order_token=token,
            tg_link=tg_link or (base + url_for("order_detail", token=token)),
            has_bot_link=bool(app.config.get("BOT_USERNAME")), active_page="order",
        )

    @app.route("/order/<token>/receipt")
    def order_receipt(token):
        order = orders.get_order_by_token(token)
        if not order:
            abort(404)
        path = orders.receipt_abs_path(order)
        if not path or not path.exists():
            abort(404)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return send_file(path, mimetype=mime, as_attachment=False,
                         download_name=f"receipt-{order['order_number']}.{path.suffix.lstrip('.')}")

    @app.route("/orders")
    def my_orders():
        tokens = list(session.get("my_orders") or [])
        raw = orders.get_orders_by_tokens(tokens)
        views = [orders.public_order(o, with_events=False) for o in raw]
        return render_template("my_orders.html", orders=views, active_page="orders")

    @app.route("/terms")
    def terms():
        return render_template("terms.html", active_page="terms")

    @app.route("/rules")
    def rules():
        return render_template("rules.html", active_page="rules")

    @app.route("/aml")
    def aml():
        return render_template("aml.html", active_page="aml")

    @app.route("/healthz")
    def healthz():
        snap = snapshot()
        return jsonify(ok=True, app=config.APP_NAME, rates_updated_at=snap.get("updated_at"))

    @app.route("/unlock", methods=["GET", "POST"])
    def unlock():
        if not app.config.get("PRIVATE_SITE"):
            return redirect(url_for("index"))
        next_url = security.safe_next_url(request.values.get("next") or "") or "/"
        if request.method == "GET" and site_access_granted():
            return redirect(next_url)
        password_enabled = bool(app.config.get("ACCESS_PASSWORD"))
        error = ""
        status = 200
        if request.method == "POST":
            key = "site:" + security.client_ip()
            if security.login_rate_limited(key):
                error = "Слишком много попыток. Попробуйте через несколько минут."
                status = 429
            elif not password_enabled:
                error = "Вход по паролю не настроен. Откройте Mini App из Telegram-бота."
                status = 403
            elif hmac.compare_digest(request.form.get("password") or "", app.config["ACCESS_PASSWORD"]):
                security.reset_login_failures(key)
                session["site_access"] = "password"
                session.permanent = True
                session.modified = True
                return redirect(next_url)
            else:
                security.record_login_failure(key)
                error = "Неверный пароль."
                status = 403
        return render_template(
            "access_gate.html", next_url=next_url, password_enabled=password_enabled, error=error,
        ), status

    # ------------------------------------------------------------------
    # Публичный API
    # ------------------------------------------------------------------
    @app.route("/api/rates")
    def api_rates():
        snap = snapshot()
        payload = pricing.build_rates_payload(snap, runtime_settings.get_fee_percent())
        payload["age_seconds"] = int(max(0, time.time() - float(snap.get("fetched_ts") or 0)))
        payload["diagnostics"] = {
            "refreshing": bool(svc().diagnostics().get("refreshing")),
            "last_error": svc().diagnostics().get("last_error", ""),
        }
        return jsonify(ok=True, rates=payload)

    @app.route("/api/quote", methods=["GET", "POST"])
    def api_quote():
        data = request.args.to_dict() if request.method == "GET" else request_data()
        try:
            quote = pricing.calculate_quote(
                (data.get("direction") or "").lower(),
                (data.get("asset") or "").upper(),
                (data.get("fiat") or "").upper(),
                data.get("amount"), snapshot(), fee_percent=runtime_settings.get_fee_percent(),
                receive_asset=(data.get("receive_asset") or "").upper(),
            )
        except pricing.PricingError as exc:
            err = orders.OrderError(exc.message, exc.code, exc.field, 422)
            return api_error(err)
        return jsonify(ok=True, quote=quote)

    @app.route("/api/orders", methods=["POST"])
    def api_create_order():
        if not app.config.get("TESTING") and security.action_rate_limited(
            "order:" + security.client_ip(), limit=20, window=600
        ):
            return api_error(orders.OrderError(
                "Слишком много заявок за короткое время. Попробуйте через несколько минут или напишите в поддержку.",
                "rate_limited", None, 429,
            ))
        data = request_data()
        tg_user = security.optional_telegram_user()
        telegram_id = int(tg_user["id"]) if tg_user else None
        try:
            order = orders.create_order(
                data, snapshot(), ip=security.client_ip(), base_url=base_url(),
                telegram_id=telegram_id, fee_percent=runtime_settings.get_fee_percent(),
            )
        except orders.OrderError as exc:
            return api_error(exc)
        remember_token(order["public_token"])
        return jsonify(ok=True, token=order["public_token"], order=orders.public_order(order)), 201

    @app.route("/api/orders/<token>")
    def api_order(token):
        order = orders.get_order_by_token(token)
        if not order:
            return jsonify(ok=False, error={"code": "not_found", "message": "Заявка не найдена."}), 404
        return jsonify(ok=True, order=orders.public_order_with_events(order))

    @app.route("/api/orders/<token>/refresh-quote", methods=["POST"])
    def api_order_refresh(token):
        try:
            order = orders.refresh_quote(token, snapshot(), base_url=base_url(), fee_percent=runtime_settings.get_fee_percent())
        except orders.OrderError as exc:
            return api_error(exc)
        return jsonify(ok=True, order=orders.public_order(order))

    @app.route("/api/orders/<token>/tx", methods=["POST"])
    def api_order_tx(token):
        data = request_data()
        try:
            order = orders.submit_tx(token, data.get("tx_hash"), base_url=base_url())
        except orders.OrderError as exc:
            return api_error(exc)
        return jsonify(ok=True, order=orders.public_order(order))

    @app.route("/api/orders/<token>/proof", methods=["POST"])
    def api_order_proof(token):
        upload = request.files.get("receipt")
        receipt_data = None
        receipt_name = ""
        if upload and upload.filename:
            receipt_name = upload.filename[:160]
            limit = config.MAX_RECEIPT_MB * 1024 * 1024
            receipt_data = upload.stream.read(limit + 1)
            if len(receipt_data) > limit:
                err = orders.OrderError(
                    f"Размер чека не должен превышать {config.MAX_RECEIPT_MB} МБ.",
                    "receipt_too_large", "receipt", 413,
                )
                return api_error(err)
        try:
            order = orders.submit_proof(
                token, request.form, receipt_data=receipt_data,
                receipt_filename=receipt_name, base_url=base_url(),
            )
        except orders.OrderError as exc:
            return api_error(exc)
        return jsonify(ok=True, order=orders.public_order(order))

    @app.route("/api/orders/<token>/cancel", methods=["POST"])
    def api_order_cancel(token):
        try:
            order = orders.cancel_by_token(token, base_url=base_url())
        except orders.OrderError as exc:
            return api_error(exc)
        return jsonify(ok=True, order=orders.public_order(order))

    @app.route("/api/my-orders")
    def api_my_orders():
        tg_user = security.optional_telegram_user()
        if tg_user:
            raw = orders.get_orders_for_telegram(tg_user["id"])
        else:
            raw = orders.get_orders_by_tokens(list(session.get("my_orders") or []))
        return jsonify(ok=True, orders=[orders.public_order(o) for o in raw])

    # ------------------------------------------------------------------
    # Telegram Mini App API
    # ------------------------------------------------------------------
    @app.route("/api/webapp/access", methods=["POST"])
    def api_webapp_access():
        if not app.config.get("PRIVATE_SITE"):
            return jsonify(ok=True)
        try:
            security.require_telegram_user()
        except security.TelegramAuthError as exc:
            return jsonify(ok=False, error={"code": "telegram_auth", "message": str(exc)}), 401
        session["site_access"] = "telegram"
        session.permanent = True
        session.modified = True
        return jsonify(ok=True)

    @app.route("/api/webapp/me")
    def api_webapp_me():
        user = security.require_telegram_user()
        return jsonify(ok=True, user={
            "id": user.get("id"), "first_name": user.get("first_name", ""),
            "last_name": user.get("last_name", ""), "username": user.get("username", ""),
            "language_code": user.get("language_code", ""),
            "photo_url": user.get("photo_url", ""),
        })

    @app.route("/api/webapp/orders")
    def api_webapp_orders():
        user = security.require_telegram_user()
        raw = orders.get_orders_for_telegram(user["id"])
        return jsonify(ok=True, orders=[orders.public_order(o) for o in raw])

    def _support_identity():
        tg_user = security.optional_telegram_user()
        telegram_id = int(tg_user["id"]) if tg_user else None
        guest_key = session.get("support_guest") or ""
        if not telegram_id and not guest_key:
            import secrets as _secrets
            guest_key = _secrets.token_urlsafe(16)
            session["support_guest"] = guest_key
            session.modified = True
        name = ""
        if tg_user:
            name = " ".join(filter(None, [tg_user.get("first_name"), tg_user.get("last_name")])).strip()
        return telegram_id, guest_key, name

    def _support_thread_for_request():
        telegram_id, guest_key, name = _support_identity()
        return support.get_or_create_thread(telegram_id=telegram_id, guest_key=guest_key, customer_name=name)

    @app.route("/api/support")
    def api_support_thread():
        thread = _support_thread_for_request()
        support.mark_user_read(thread["id"])
        after_id = request.args.get("after") or 0
        try:
            after_id = int(after_id)
        except (TypeError, ValueError):
            after_id = 0
        return jsonify(
            ok=True,
            thread={"id": thread["id"], "status": thread["status"], "unread_user": 0},
            messages=support.public_messages(thread["id"], after_id=after_id),
        )

    @app.route("/api/support", methods=["POST"])
    def api_support_send():
        if not app.config.get("TESTING") and security.action_rate_limited(
            "support:" + security.client_ip(), limit=30, window=60
        ):
            return api_error(orders.OrderError(
                "Слишком много сообщений. Подождите минуту и попробуйте снова.",
                "rate_limited", None, 429,
            ))
        data = request_data()
        thread = _support_thread_for_request()
        try:
            support.user_send(thread, data.get("body") or data.get("message"), base_url=base_url())
        except orders.OrderError as exc:
            return api_error(exc)
        support.mark_user_read(thread["id"])
        return jsonify(ok=True, messages=support.public_messages(thread["id"]))

    @app.route("/api/webapp/link", methods=["POST"])
    def api_webapp_link():
        user = security.require_telegram_user()
        data = request_data()
        token = (data.get("token") or "").strip()
        if not token:
            return jsonify(ok=False, error={"code": "token_required", "message": "Не указан токен заявки."}), 422
        try:
            order = orders.link_order_to_telegram(token, user["id"])
        except orders.OrderError as exc:
            return api_error(exc)
        return jsonify(ok=True, order=orders.public_order(order))

    # ------------------------------------------------------------------
    # Админка: вход
    # ------------------------------------------------------------------
    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if security.is_admin():
            return redirect(url_for("admin_dashboard"))
        next_url = security.safe_next_url(request.values.get("next"))
        if request.method == "POST":
            ip_key = security.client_ip()
            login = orders.clean(request.form.get("login"), 64)
            login_key = "login:" + login.lower()[:64]
            # По IP — 8 попыток, по логину — 20 (защита от распределённого перебора
            # и от ложной блокировки одним злоумышленником за прокси).
            if security.login_rate_limited(ip_key) or security.login_rate_limited(login_key, limit=20):
                flash("Слишком много попыток входа. Подождите 10 минут.", "error")
                return render_template("admin/login.html", next_url=next_url, login_value=""), 429
            password = request.form.get("password") or ""
            with database.db_session() as conn:
                row = conn.execute("SELECT * FROM admin_users WHERE login = ?", (login,)).fetchone()
            if row and check_password_hash(row["password_hash"], password):
                security.reset_login_failures(ip_key)
                security.reset_login_failures(login_key)
                session.clear()
                nonce = secrets.token_urlsafe(24)
                database.set_setting("admin_session_nonce", nonce)
                session["admin_id"] = row["id"]
                session["admin_login"] = row["login"]
                session["admin_nonce"] = nonce
                session.permanent = True
                security.get_csrf_token()
                return redirect(next_url or url_for("admin_dashboard"))
            security.record_login_failure(ip_key)
            security.record_login_failure(login_key)
            flash("Неверный логин или пароль.", "error")
            return render_template("admin/login.html", next_url=next_url, login_value=login), 401
        return render_template("admin/login.html", next_url=next_url, login_value="")

    @app.route("/admin/logout", methods=["POST"])
    def admin_logout():
        session.pop("admin_id", None)
        session.pop("admin_login", None)
        session.pop("admin_nonce", None)
        database.set_setting("admin_session_nonce", "")
        flash("Вы вышли из админ-панели.", "success")
        return redirect(url_for("admin_login"))

    # ------------------------------------------------------------------
    # Админка: обзор и заявки
    # ------------------------------------------------------------------
    @app.route("/admin")
    @security.admin_required
    def admin_dashboard():
        stats = orders.admin_stats()
        recent = orders.recent_admin_orders(8)
        diag = svc().diagnostics()
        snap = snapshot()
        missing = orders.missing_wallet_settings()
        admin_chat = database.get_admin_chat_id()
        with database.db_session() as conn:
            pending = conn.execute("SELECT COUNT(*) AS c FROM notifications WHERE status = 'pending'").fetchone()["c"]
            failed = conn.execute("SELECT COUNT(*) AS c FROM notifications WHERE status = 'failed'").fetchone()["c"]
        return render_template(
            "admin/dashboard.html", stats=stats, recent=recent, diag=diag,
            source=snap.get("source", {}), missing_wallets=missing, admin_chat=admin_chat,
            pending_notifications=pending, failed_notifications=failed,
            support_unread=support.unread_admin_count(),
            active_admin="dashboard",
        )

    @app.route("/admin/orders")
    @security.admin_required
    def admin_orders():
        group = request.args.get("group") or ""
        if group not in STATUS_GROUPS:
            group = ""
        q = orders.clean(request.args.get("q"), 80)
        try:
            page = max(1, int(request.args.get("page") or 1))
        except ValueError:
            page = 1
        limit = 25
        items, total = orders.query_admin_orders(group=group, q=q, limit=limit, offset=(page - 1) * limit)
        pages = max(1, (total + limit - 1) // limit)
        stats = orders.admin_stats()
        return render_template(
            "admin/orders.html", items=items, total=total, page=page, pages=pages,
            group=group, q=q, stats=stats, active_admin="orders",
        )

    @app.route("/admin/orders/<int:order_id>")
    @security.admin_required
    def admin_order_detail(order_id):
        raw = orders.get_order(order_id)
        if not raw:
            abort(404)
        order = orders.decorate_order(raw, with_events=True)
        diag = svc().diagnostics()
        default_wallet = orders.get_default_wallet(order["asset"], order["network"]) if order["direction"] in ("sell", "swap") else ""
        receipt_exists = bool(orders.receipt_abs_path(order) and orders.receipt_abs_path(order).exists())
        return render_template(
            "admin/order_detail.html", order=order, diag=diag, default_wallet=default_wallet,
            receipt_exists=receipt_exists, active_admin="orders",
        )

    @app.route("/admin/orders/<int:order_id>/address", methods=["POST"])
    @security.admin_required
    def admin_order_address(order_id):
        try:
            order = orders.admin_set_address(
                order_id, request.form.get("deposit_address"),
                save_default=orders.as_bool(request.form.get("save_default")),
                note=request.form.get("note"), base_url=base_url(),
            )
            flash(f"Адрес для заявки {order['order_number']} сохранён.", "success")
        except orders.OrderError as exc:
            flash(exc.message, "error")
        return redirect(url_for("admin_order_detail", order_id=order_id))

    @app.route("/admin/orders/<int:order_id>/requisites", methods=["POST"])
    @security.admin_required
    def admin_order_requisites(order_id):
        try:
            order = orders.admin_set_requisites(
                order_id, request.form, base_url=base_url(),
            )
            flash(f"Реквизиты для заявки {order['order_number']} сохранены и отправлены клиенту.", "success")
        except orders.OrderError as exc:
            flash(exc.message, "error")
        return redirect(url_for("admin_order_detail", order_id=order_id))

    @app.route("/admin/orders/<int:order_id>/action", methods=["POST"])
    @security.admin_required
    def admin_order_action(order_id):
        action = request.form.get("action") or ""
        try:
            order = orders.admin_transition(
                order_id, action, note=request.form.get("note", ""),
                payout_reference=request.form.get("payout_reference", ""),
                payout_tx_hash=request.form.get("payout_tx_hash", ""), base_url=base_url(),
            )
            labels = {"confirm_receipt": "Средства подтверждены, заявка переведена в работу.",
                      "complete": "Заявка завершена.", "reject": "Заявка отклонена.",
                      "cancel": "Заявка отменена."}
            flash(f"{labels.get(action, 'Статус обновлён')} {order['order_number']}", "success")
        except orders.OrderError as exc:
            flash(exc.message, "error")
        return redirect(url_for("admin_order_detail", order_id=order_id))

    @app.route("/admin/orders/<int:order_id>/note", methods=["POST"])
    @security.admin_required
    def admin_order_note(order_id):
        try:
            orders.admin_update_internal_note(order_id, request.form.get("admin_comment"))
            flash("Внутренняя заметка сохранена.", "success")
        except orders.OrderError as exc:
            flash(exc.message, "error")
        return redirect(url_for("admin_order_detail", order_id=order_id))

    @app.route("/admin/orders/<int:order_id>/receipt")
    @security.admin_required
    def admin_receipt(order_id):
        order = orders.get_order(order_id)
        if not order:
            abort(404)
        path = orders.receipt_abs_path(order)
        if not path or not path.exists():
            abort(404)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return send_file(path, mimetype=mime, as_attachment=False,
                         download_name=f"receipt-{order['order_number']}.{path.suffix.lstrip('.')}")

    @app.route("/admin/feed")
    @security.admin_required
    def admin_feed():
        """Резервная лента уведомлений, если Telegram-бот ещё не подключён."""
        path = database.get_instance_dir() / "admin_feed.jsonl"
        entries = []
        if path.exists():
            try:
                lines = path.read_text(encoding="utf-8").splitlines()[-80:]
                for line in reversed(lines):
                    try:
                        entries.append(json.loads(line))
                    except ValueError:
                        continue
            except OSError:
                entries = []
        return jsonify(ok=True, entries=entries)

    # ------------------------------------------------------------------
    # Админка: настройки
    # ------------------------------------------------------------------
    @app.route("/admin/settings")
    @security.admin_required
    def admin_settings():
        wallets = {}
        for key, info in NETWORKS.items():
            wallets[key] = orders.get_default_wallet(info["asset"], info["network"])
        diag = svc().diagnostics()
        snap = snapshot()
        admin_chat = database.get_admin_chat_id()
        link_code = database.get_admin_link_code()
        bot_username = (app.config.get("BOT_USERNAME") or "").lstrip("@")
        admin_link_url = f"https://t.me/{bot_username}?start=admin_{link_code}" if bot_username else ""
        with database.db_session() as conn:
            row = conn.execute("SELECT password_hash FROM admin_users WHERE id = ?",
                               (session.get("admin_id"),)).fetchone()
        is_default_password = bool(row and check_password_hash(row["password_hash"], config.DEFAULT_ADMIN_PASSWORD))
        env_chat = str(config.ADMIN_TELEGRAM_ID or "").strip()
        return render_template(
            "admin/settings.html", wallets=wallets, diag=diag, source=snap.get("source", {}),
            admin_chat=admin_chat, admin_link_url=admin_link_url, env_chat=env_chat,
            admin_login=session.get("admin_login", ""), is_default_password=is_default_password,
            missing_wallets=orders.missing_wallet_settings(),
            pricing_settings=runtime_settings.get_all(),
            active_admin="settings",
        )

    @app.route("/admin/settings/wallets", methods=["POST"])
    @security.admin_required
    def admin_settings_wallets():
        errors = []
        new_values = {}
        for key, info in NETWORKS.items():
            field_name = f"wallet_{info['asset']}_{info['network']}"
            value = orders.clean(request.form.get(field_name), 160)
            if value and not orders.validate_wallet(info["network"], value):
                errors.append(f"{info['label']}: некорректный адрес.")
            new_values[key] = value
        if errors:
            flash("Настройки не сохранены. " + " ".join(errors), "error")
            return redirect(url_for("admin_settings") + "#wallets")
        with database.db_session() as conn:
            for key, value in new_values.items():
                info = NETWORKS[key]
                orders.set_default_wallet(info["asset"], info["network"], value, conn=conn)
        flash("Адреса для приёма криптовалюты сохранены.", "success")
        return redirect(url_for("admin_settings") + "#wallets")

    @app.route("/admin/settings/pricing", methods=["POST"])
    @security.admin_required
    def admin_settings_pricing():
        try:
            saved = runtime_settings.set_all(
                request.form.get("fee_percent"),
                request.form.get("min_order_usd"),
                request.form.get("max_order_usd"),
            )
        except ValueError as exc:
            flash("Настройки не сохранены. " + str(exc), "error")
        else:
            flash(
                "Спред и лимиты сохранены: "
                f"спред {format_fee_percent(saved['fee_percent'])}%, "
                f"лимиты ${pricing._plain(saved['min_order_usd'])} – ${pricing._plain(saved['max_order_usd'])}.",
                "success",
            )
        return redirect(url_for("admin_settings") + "#pricing")

    @app.route("/admin/settings/pricing/reset", methods=["POST"])
    @security.admin_required
    def admin_settings_pricing_reset():
        runtime_settings.reset_all()
        flash("Спред и лимиты возвращены к значениям по умолчанию (config/.env).", "success")
        return redirect(url_for("admin_settings") + "#pricing")

    @app.route("/admin/settings/telegram", methods=["POST"])
    @security.admin_required
    def admin_settings_telegram():
        value = orders.clean(request.form.get("telegram_admin_id"), 32)
        if value and not re.match(r"^-?\d{5,20}$", value):
            flash("Telegram ID должен состоять из цифр (для групп — начинаться с минуса).", "error")
            return redirect(url_for("admin_settings") + "#telegram")
        database.set_setting("telegram_admin_id", value)
        if value:
            flash("Telegram ID администратора сохранён. Новые заявки придут в этот чат.", "success")
        else:
            fallback = str(config.ADMIN_TELEGRAM_ID or "").strip()
            flash(
                "Поле очищено. " + (f"Используется ADMIN_TELEGRAM_ID из .env: {fallback}." if fallback
                                   else "Уведомления в Telegram приходить не будут, пока не указан ID."),
                "success",
            )
        return redirect(url_for("admin_settings") + "#telegram")

    @app.route("/admin/settings/link-code", methods=["POST"])
    @security.admin_required
    def admin_settings_link_code():
        database.rotate_admin_link_code()
        flash("Код привязки Telegram обновлён. Старая ссылка больше не действует.", "success")
        return redirect(url_for("admin_settings") + "#telegram")

    @app.route("/admin/settings/password", methods=["POST"])
    @security.admin_required
    def admin_settings_password():
        current = request.form.get("current_password") or ""
        new = request.form.get("new_password") or ""
        confirm = request.form.get("new_password_confirm") or ""
        with database.db_session() as conn:
            row = conn.execute("SELECT * FROM admin_users WHERE id = ?", (session.get("admin_id"),)).fetchone()
        if not row or not check_password_hash(row["password_hash"], current):
            flash("Текущий пароль указан неверно.", "error")
        elif len(new) < 10:
            flash("Новый пароль должен быть не короче 10 символов.", "error")
        elif new != confirm:
            flash("Новый пароль и подтверждение не совпадают.", "error")
        elif new == current:
            flash("Новый пароль должен отличаться от текущего.", "error")
        else:
            with database.db_session() as conn:
                conn.execute(
                    "UPDATE admin_users SET password_hash = ?, updated_at = ? WHERE id = ?",
                    (generate_password_hash(new), database.iso(), row["id"]),
                )
            # Смена пароля завершает все прежние сессии, кроме текущей.
            nonce = secrets.token_urlsafe(24)
            database.set_setting("admin_session_nonce", nonce)
            session["admin_nonce"] = nonce
            flash("Пароль администратора изменён.", "success")
        return redirect(url_for("admin_settings") + "#password")

    @app.route("/admin/support")
    @security.admin_required
    def admin_support():
        threads = support.list_threads(80)
        return render_template(
            "admin/support.html", threads=threads, active_admin="support",
            unread=support.unread_admin_count(),
        )

    @app.route("/admin/support/<int:thread_id>")
    @security.admin_required
    def admin_support_thread(thread_id):
        thread = support.get_thread(thread_id)
        if not thread:
            abort(404)
        support.mark_admin_read(thread_id)
        messages = support.list_messages(thread_id)
        return render_template(
            "admin/support_thread.html", thread=thread, messages=messages,
            active_admin="support",
        )

    @app.route("/admin/support/<int:thread_id>/reply", methods=["POST"])
    @security.admin_required
    def admin_support_reply(thread_id):
        try:
            support.admin_reply(thread_id, request.form.get("body"), base_url=base_url())
            flash("Ответ отправлен в Mini App.", "success")
        except orders.OrderError as exc:
            flash(exc.message, "error")
        return redirect(url_for("admin_support_thread", thread_id=thread_id))

    @app.route("/admin/support/<int:thread_id>/close", methods=["POST"])
    @security.admin_required
    def admin_support_close(thread_id):
        try:
            support.close_thread(thread_id)
            flash("Диалог закрыт.", "success")
        except orders.OrderError as exc:
            flash(exc.message, "error")
        return redirect(url_for("admin_support"))

    @app.route("/admin/rates/refresh", methods=["POST"])
    @security.admin_required
    def admin_rates_refresh():
        started = bool(svc().refresh_async(force=True))
        old_updated = snapshot().get("updated_at", "")
        wants_json = (request.headers.get("X-Requested-With") == "fetch"
                      or "application/json" in (request.headers.get("Accept") or ""))
        if wants_json:
            return jsonify(ok=True, started=started, old_updated_at=old_updated,
                           message="Обновление курсов запущено." if started else "Обновление уже выполняется.")
        flash("Обновление курсов запущено в фоне. Данные появятся после завершения загрузки." if started
              else "Обновление курсов уже выполняется.", "success")
        target = request.form.get("next") or url_for("admin_dashboard")
        return redirect(security.safe_next_url(target) or url_for("admin_dashboard"))

    # ------------------------------------------------------------------
    # Ошибки
    # ------------------------------------------------------------------
    def wants_json():
        return request.path.startswith("/api/")

    @app.errorhandler(orders.OrderError)
    def handle_order_error(error):
        if wants_json():
            return api_error(error)
        return render_template("error.html", code=error.status_code,
                               title="Ошибка запроса", message=error.message), error.status_code

    @app.errorhandler(security.TelegramAuthError)
    def handle_telegram_error(error):
        return jsonify(ok=False, error={"code": "telegram_auth_failed", "message": str(error)}), 401

    @app.errorhandler(400)
    def handle_400(error):
        message = getattr(error, "description", "") or "Некорректный запрос."
        if wants_json():
            return jsonify(ok=False, error={"code": "bad_request", "message": message}), 400
        return render_template("error.html", code=400, title="Некорректный запрос", message=message), 400

    @app.errorhandler(404)
    def handle_404(error):
        if wants_json():
            return jsonify(ok=False, error={"code": "not_found", "message": "Ресурс не найден."}), 404
        return render_template("error.html", code=404, title="Страница не найдена",
                               message="Возможно, ссылка устарела или в адресе опечатка."), 404

    @app.errorhandler(413)
    def handle_413(error):
        message = f"Файл слишком большой. Максимальный размер чека — {config.MAX_RECEIPT_MB} МБ."
        if wants_json() or request.path.startswith("/api/"):
            return jsonify(ok=False, error={"code": "payload_too_large", "message": message, "field": "receipt"}), 413
        return render_template("error.html", code=413, title="Файл слишком большой", message=message), 413

    @app.errorhandler(500)
    def handle_500(error):
        log.exception("Внутренняя ошибка: %s", error)
        if wants_json():
            return jsonify(ok=False, error={"code": "server_error", "message": "Внутренняя ошибка сервера."}), 500
        return render_template("error.html", code=500, title="Внутренняя ошибка",
                               message="Что-то пошло не так. Попробуйте обновить страницу чуть позже."), 500

    return app


app = create_app()


if __name__ == "__main__":
    host = (os.environ.get("HOST") or "127.0.0.1").strip()
    port = int((os.environ.get("PORT") or "5000").strip())
    debug = (os.environ.get("FLASK_DEBUG") or "0").strip() == "1"
    app.run(host=host, port=port, debug=debug, threaded=True)
