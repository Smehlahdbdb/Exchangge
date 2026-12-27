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
        serve(app, host=host, port=port, threads=8)
    finally:
        if bot and bot.poll() is None:
            bot.terminate()


if __name__ == "__main__":
    main()
