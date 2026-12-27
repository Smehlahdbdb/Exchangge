# -*- coding: utf-8 -*-
"""Служебные команды ShadowEchange.

  python manage.py refresh-rates    — принудительно обновить курсы (Google Finance + резерв)
  python manage.py set-password     — задать новый пароль администратору
  python manage.py stats            — сводка по заявкам
  python manage.py init-db          — создать таблицы и администратора
"""

import argparse
import getpass
import sys
import time

from werkzeug.security import generate_password_hash

import config
import database
import orders
import pricing
import rates


def cmd_refresh_rates(_args):
    service = rates.RateService()
    started = time.time()
    ok = service.refresh_blocking(force=True)
    snap = service.get_snapshot()
    src = snap.get("source", {})
    print(f"Обновление: {'успешно' if ok else 'ошибка'} за {time.time() - started:.1f} с")
    print(f"Источник: {src.get('label')} ({src.get('mode')})")
    print(f"Google Finance: {src.get('google_count')}/{src.get('total_count')} котировок")
    print(f"Фиат из Google: {', '.join(src.get('fiat_google', [])) or '—'}")
    print(f"Крипта из Google: {', '.join(src.get('crypto_google', [])) or '—'}")
    print(f"Резерв/кэш: фиат — {', '.join(src.get('fiat_other', [])) or '—'}; "
          f"крипта — {', '.join(src.get('crypto_other', [])) or '—'}")
    print(f"Обновлено: {snap.get('updated_at')}")
    if service.diagnostics().get("last_error"):
        print("Последняя ошибка:", service.diagnostics()["last_error"])
    # Короткая проверка расчёта
    import runtime_settings
    payload = pricing.build_rates_payload(snap, runtime_settings.get_fee_percent())
    if payload:
        pair = payload["pairs"]["USDT"]["RUB"]
        print(f"USDT/RUB: Google {pair['google_rate']} · продажа {pair['sell_rate']} · покупка {pair['buy_rate']}")
    return 0 if ok else 1


def cmd_set_password(args):
    database.init_db()
    login = args.login or config.DEFAULT_ADMIN_LOGIN
    password = args.password
    if not password:
        password = getpass.getpass("Новый пароль (минимум 10 символов): ")
        confirm = getpass.getpass("Повторите пароль: ")
        if password != confirm:
            print("Пароли не совпадают.")
            return 1
    if len(password) < 10:
        print("Пароль должен быть не короче 10 символов.")
        return 1
    with database.db_session() as conn:
        row = conn.execute("SELECT id FROM admin_users WHERE login = ?", (login,)).fetchone()
        if row:
            conn.execute(
                "UPDATE admin_users SET password_hash = ?, updated_at = ? WHERE id = ?",
                (generate_password_hash(password), database.iso(), row["id"]),
            )
            print(f"Пароль администратора «{login}» обновлён.")
        else:
            conn.execute(
                "INSERT INTO admin_users (login, password_hash, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (login, generate_password_hash(password), database.iso(), database.iso()),
            )
            print(f"Администратор «{login}» создан.")
    return 0


def cmd_stats(_args):
    stats = orders.admin_stats()
    print(f"Всего заявок: {stats['total']}")
    for status, count in stats["counts"].items():
        print(f"  {status:22s} {count}")
    print(f"Завершено на сумму ≈ ${stats['completed_usd']:.2f}")
    print(f"Создано сегодня: {stats['created_today']}, завершено сегодня: {stats['completed_today']}")
    return 0


def cmd_init_db(_args):
    database.init_db()
    print(f"База готова: {database.get_db_path()}")
    print(f"Администратор: {config.DEFAULT_ADMIN_LOGIN}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="ShadowEchange management")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("refresh-rates", help="обновить курсы").set_defaults(func=cmd_refresh_rates)
    p = sub.add_parser("set-password", help="сменить пароль администратора")
    p.add_argument("--login", default="")
    p.add_argument("--password", default="")
    p.set_defaults(func=cmd_set_password)
    sub.add_parser("stats", help="статистика заявок").set_defaults(func=cmd_stats)
    sub.add_parser("init-db", help="инициализировать базу").set_defaults(func=cmd_init_db)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
