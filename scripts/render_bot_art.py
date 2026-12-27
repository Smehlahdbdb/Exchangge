# -*- coding: utf-8 -*-
"""Рендер графики для Telegram-бота ShadowEchange.

Исходники лежат в design/:
  • design/bot-avatar.svg  -> static/img/bot-avatar.png (1024x1024) и bot-avatar-512.png
  • design/bot-banner.html -> static/img/bot-banner.png (1600x900)

Баннер — шаблон: название сервиса (APP_NAME), комиссия, срок фиксации курса и
лимиты подставляются из config.py / переменных окружения при каждом рендере.

Для рендера используется headless Microsoft Edge / Google Chrome (Chromium).
Запуск:  python scripts/render_bot_art.py
"""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import pricing  # noqa: E402
from constants import format_fee_percent  # noqa: E402

DESIGN = ROOT / "design"
IMG = ROOT / "static" / "img"
FONTS_DIR = ROOT / "static" / "fonts"
BASE_WORDMARK_SIZE = 134


def format_limit(value) -> str:
    """'50000' -> '50&nbsp;000' (неразрывный пробел, чтобы число не рвалось)."""
    text = pricing._plain(value)
    whole, dot, frac = text.partition(".")
    sign = ""
    if whole.startswith("-"):
        sign, whole = "-", whole[1:]
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    return sign + "&nbsp;".join(groups) + (dot + frac if dot else "")


def wordmark_size(main: str, accent: str) -> int:
    longest = max(len(main or ""), len(accent or ""), 1)
    return max(34, min(BASE_WORDMARK_SIZE, int(848 / (0.90 * longest))))


def banner_context() -> dict:
    app_name = config.clean_app_name(config.APP_NAME)
    brand_main, brand_accent = config.split_brand_name(app_name)
    lines = f'<span class="w1">{html.escape(brand_main)}</span>'
    if brand_accent:
        lines += f'<span class="w2">{html.escape(brand_accent)}</span>'
    ttl = int(config.QUOTE_TTL_MINUTES)
    return {
        "app_name": html.escape(app_name),
        "wordmark_lines": lines,
        "wordmark_size": wordmark_size(brand_main, brand_accent),
        "fee_percent": html.escape(format_fee_percent(config.FEE_PERCENT)),
        "quote_ttl": config.minutes_label(ttl),
        "min_usd": format_limit(config.MIN_ORDER_USD),
        "max_usd": format_limit(config.MAX_ORDER_USD),
    }


def build_banner_html() -> str:
    source = (DESIGN / "bot-banner.html").read_text(encoding="utf-8")
    context = banner_context()
    rendered = re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(context.get(m.group(1), m.group(0))), source)
    fonts_uri = FONTS_DIR.as_uri().rstrip("/") + "/"
    return rendered.replace('url("../static/fonts/', f'url("{fonts_uri}')

EDGE_CANDIDATES = [
    os.environ.get("BROWSER_BIN", ""),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    shutil.which("msedge") or "",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
    shutil.which("chromium-browser") or "",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]


def find_browser() -> str:
    for candidate in EDGE_CANDIDATES:
        if candidate and Path(candidate).exists():
            return candidate
    raise SystemExit("Не найден Chromium-браузер (Edge/Chrome). Укажите BROWSER_BIN.")


def render(browser: str, url: str, out_png: Path, width: int, height: int, profile: Path) -> None:
    """Рендерит страницу в 2x (если доступен Pillow) и уменьшает LANCZOS — так текст и линии глаже."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    scale = 2 if Image is not None else 1
    raw_png = out_png.with_name(out_png.stem + "@raw.png")
    if raw_png.exists():
        raw_png.unlink()
    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--no-first-run",
        "--disable-extensions",
        f"--force-device-scale-factor={scale}",
        f"--window-size={width},{height}",
        "--virtual-time-budget=4000",
        f"--user-data-dir={profile}",
        f"--screenshot={raw_png}",
        url,
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, creationflags=flags)
    if result.returncode != 0 or not raw_png.exists():
        raise SystemExit(f"Не удалось отрендерить {out_png.name} (код {result.returncode}).")
    if Image is None:
        raw_png.replace(out_png)
        return
    with Image.open(raw_png) as im:
        expected = (width * scale, height * scale)
        if im.size != expected:
            raise SystemExit(f"{out_png.name}: ожидался размер {expected}, получен {im.size}.")
        final = im.convert("RGB").resize((width, height), Image.LANCZOS)
        final.save(out_png, optimize=True)
    raw_png.unlink(missing_ok=True)


def main() -> int:
    browser = find_browser()
    IMG.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="shadow-art-") as tmp:
        tmp_dir = Path(tmp)
        profile = tmp_dir / "profile"

        # Аватар: SVG оборачиваем в HTML, чтобы гарантированно получить кадр 1024x1024 без полей.
        svg = (DESIGN / "bot-avatar.svg").read_text(encoding="utf-8")
        avatar_html = tmp_dir / "avatar.html"
        avatar_html.write_text(
            "<!doctype html><meta charset='utf-8'><style>html,body{margin:0;padding:0;background:#050708;overflow:hidden}"
            "svg{display:block;width:1024px;height:1024px}</style>" + svg,
            encoding="utf-8",
        )
        avatar_out = IMG / "bot-avatar.png"
        render(browser, avatar_html.as_uri(), avatar_out, 1024, 1024, profile)

        banner_html = tmp_dir / "banner.html"
        banner_html.write_text(build_banner_html(), encoding="utf-8")
        banner_out = IMG / "bot-banner.png"
        render(browser, banner_html.as_uri(), banner_out, 1600, 900, profile)

    if Image is not None:
        with Image.open(avatar_out) as im:
            im.resize((512, 512), Image.LANCZOS).save(IMG / "bot-avatar-512.png", optimize=True)

    for name in ("bot-avatar.png", "bot-avatar-512.png", "bot-banner.png"):
        path = IMG / name
        if path.exists():
            size = ""
            if Image is not None:
                with Image.open(path) as im:
                    size = f" {im.width}x{im.height}"
            print(f"OK  {path.relative_to(ROOT)}  {path.stat().st_size} байт{size}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
