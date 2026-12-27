# -*- coding: utf-8 -*-
"""Валюта по умолчанию по IP: KZ -> KZT, KG -> KGS, остальные -> RUB.

Страна определяется через ipwho.is (без ключа). Для приватных/локальных IP,
Европы, VPN и при любой ошибке lookup возвращается RUB.
"""

import ipaddress
import logging
import threading
import time

import requests
from flask import request

import config
import security

log = logging.getLogger("shadowechange.geo")

DEFAULT_FIAT = "RUB"
COUNTRY_TO_FIAT = {"KZ": "KZT", "KG": "KGS"}

_CACHE_TTL = 6 * 3600
_CACHE_ERROR_TTL = 600
_CACHE_LIMIT = 2048
_cache = {}
_cache_lock = threading.Lock()


def clear_cache():
    with _cache_lock:
        _cache.clear()


def is_public_ip(value):
    try:
        ip = ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return False
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
        or ip.is_reserved or ip.is_unspecified
    )


def fiat_for_country(country_code):
    return COUNTRY_TO_FIAT.get(str(country_code or "").upper(), DEFAULT_FIAT)


def lookup_country(ip, timeout=None):
    """Возвращает двухбуквенный код страны по публичному IP или None."""
    ip = str(ip or "").strip()
    if not is_public_ip(ip):
        return None
    now = time.time()
    with _cache_lock:
        cached = _cache.get(ip)
        if cached:
            country, saved_at, ttl = cached
            if now - saved_at < ttl:
                return country
    url = config.GEOIP_LOOKUP_URL.format(ip=ip)
    country = None
    try:
        resp = requests.get(
            url,
            timeout=timeout or config.GEOIP_TIMEOUT,
            headers={"Accept": "application/json", "User-Agent": "ShadowEchange/1.0"},
        )
        if resp.ok:
            data = resp.json()
            if isinstance(data, dict) and data.get("success") is not False:
                code = str(data.get("country_code") or "").upper()
                if len(code) == 2 and code.isalpha():
                    country = code
    except (requests.RequestException, ValueError) as exc:
        log.info("Не удалось определить страну по IP: %s", exc)
        country = None
    ttl = _CACHE_TTL if country else _CACHE_ERROR_TTL
    with _cache_lock:
        if len(_cache) >= _CACHE_LIMIT and ip not in _cache:
            oldest = min(_cache, key=lambda key: _cache[key][1])
            _cache.pop(oldest, None)
        _cache[ip] = (country, now, ttl)
    return country


def request_ip():
    for header in ("CF-Connecting-IP", "True-Client-IP", "X-Real-IP"):
        value = (request.headers.get(header) or "").strip()
        if value:
            return value
    return security.client_ip()


def default_fiat_for_ip(ip):
    if not config.GEO_DEFAULT_FIAT:
        return DEFAULT_FIAT
    return fiat_for_country(lookup_country(ip))


def default_fiat_for_request():
    if not config.GEO_DEFAULT_FIAT:
        return DEFAULT_FIAT
    return default_fiat_for_ip(request_ip())
