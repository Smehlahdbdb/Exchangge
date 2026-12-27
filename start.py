# -*- coding: utf-8 -*-
"""Продакшен-запуск: WSGI-сайт и, если задан токен, Telegram-бот."""

import os
import subprocess
import sys

from waitress import serve

from app import app


def main():
    host = (os.environ.get("HOST") or "0.0.0.0").strip()
    port = int((os.environ.get("PORT") or "8000").strip())
    bot = None
    if (os.environ.get("BOT_TOKEN") or "").strip():
        bot = subprocess.Popen([sys.executable, "bot.py"])
    try:
        # За обратным прокси хостинга (Hostless/Render/Koyeb/Railway) Waitress по умолчанию
        # вырезает X-Forwarded-* — из-за этого все клиенты выглядели как 127.0.0.1
        # (ломались определение страны по IP и лимиты входа). Доверяем ближайшему прокси
        # и берём последний (самый правый) хоп X-Forwarded-For.
        serve(
            app, host=host, port=port, threads=8,
            trusted_proxy="*",
            trusted_proxy_count=1,
            trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto"},
        )
    finally:
        if bot and bot.poll() is None:
            bot.terminate()


if __name__ == "__main__":
    main()
