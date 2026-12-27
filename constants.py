# -*- coding: utf-8 -*-
"""Справочники ShadowEchange: валюты, активы, сети, банки, статусы."""

from collections import OrderedDict
import re

FIATS = OrderedDict([
    ("RUB", {
        "name": "Российский рубль", "symbol": "₽", "country": "RU",
        "banks": ["Сбербанк", "Т-Банк", "ВТБ", "Альфа-Банк", "Райффайзенбанк",
                  "Газпромбанк", "Совкомбанк", "Почта Банк", "Озон Банк", "Другой банк"],
    }),
    ("KZT", {
        "name": "Казахстанский тенге", "symbol": "₸", "country": "KZ",
        "banks": ["Kaspi Bank", "Halyk Bank", "Freedom Bank", "Bank CenterCredit",
                  "ForteBank", "Jusan Bank", "Bereke Bank", "Другой банк"],
    }),
    ("BYN", {
        "name": "Белорусский рубль", "symbol": "Br", "country": "BY",
        "banks": ["Беларусбанк", "Белагропромбанк", "БПС-Сбербанк", "Приорбанк",
                  "МТБанк", "Альфа-Банк", "Другой банк"],
    }),
    ("UAH", {
        "name": "Украинская гривна", "symbol": "₴", "country": "UA",
        "banks": ["ПриватБанк", "monobank", "Ощадбанк", "Райффайзен Банк",
                  "ПУМБ", "Sense Bank", "Другой банк"],
    }),
    ("UZS", {
        "name": "Узбекский сум", "symbol": "so'm", "country": "UZ",
        "banks": ["Kapitalbank", "Asakabank", "Ipoteka Bank", "Hamkorbank",
                  "TBC Bank UZ", "Другой банк"],
    }),
    ("KGS", {
        "name": "Киргизский сом", "symbol": "сом", "country": "KG",
        "banks": ["MBank", "Optima Bank", "Bakai Bank", "DemirBank",
                  "РСК Банк", "Другой банк"],
    }),
    ("TJS", {
        "name": "Таджикский сомони", "symbol": "с.", "country": "TJ",
        "banks": ["Амонатбанк", "Ориёнбанк", "Эсхата", "Душанбе Сити", "Другой банк"],
    }),
    ("TMT", {
        "name": "Туркменский манат", "symbol": "m", "country": "TM",
        "banks": ["Rysgal Bank", "Dayhan Bank", "Halkbank TM", "Другой банк"],
    }),
    ("AZN", {
        "name": "Азербайджанский манат", "symbol": "₼", "country": "AZ",
        "banks": ["Kapital Bank", "ABB", "Bank of Baku", "Unibank",
                  "Xalq Bank", "Другой банк"],
    }),
    ("AMD", {
        "name": "Армянский драм", "symbol": "֏", "country": "AM",
        "banks": ["Ameriabank", "Ardshinbank", "ACBA Bank", "IDBank",
                  "Unibank AM", "Другой банк"],
    }),
    ("GEL", {
        "name": "Грузинский лари", "symbol": "₾", "country": "GE",
        "banks": ["Bank of Georgia", "TBC Bank", "Liberty Bank", "BasisBank", "Другой банк"],
    }),
    ("MDL", {
        "name": "Молдавский лей", "symbol": "L", "country": "MD",
        "banks": ["MAIB", "Moldindconbank", "Victoriabank", "OTP Bank MD", "Другой банк"],
    }),
])

FIAT_DECIMALS = 2

CRYPTO = OrderedDict([
    ("USDT", {
        "name": "Tether USD", "symbol": "₮", "color": "#26A17B", "decimals": 6,
        "networks": ["TRC20", "TON", "ERC20", "BEP20"],
        "network_labels": {
            "TRC20": "TRON (TRC20)", "TON": "TON",
            "ERC20": "Ethereum (ERC20)", "BEP20": "BNB Chain (BEP20)",
        },
    }),
    ("BTC", {
        "name": "Bitcoin", "symbol": "₿", "color": "#F7931A", "decimals": 8,
        "networks": ["Bitcoin"], "network_labels": {"Bitcoin": "Bitcoin"},
    }),
    ("ETH", {
        "name": "Ethereum", "symbol": "Ξ", "color": "#8C9EFF", "decimals": 6,
        "networks": ["ERC20"], "network_labels": {"ERC20": "Ethereum (ERC20)"},
    }),
    ("GRAM", {
        "name": "Gram", "symbol": "◈", "color": "#2AA7F7", "decimals": 6,
        "networks": ["TON"], "network_labels": {"TON": "TON"},
    }),
    ("TRX", {
        "name": "TRON", "symbol": "◉", "color": "#FF4B4B", "decimals": 6,
        "networks": ["TRC20"], "network_labels": {"TRC20": "TRON (TRC20)"},
    }),
    ("SOL", {
        "name": "Solana", "symbol": "◎", "color": "#14F195", "decimals": 6,
        "networks": ["Solana"], "network_labels": {"Solana": "Solana"},
    }),
    ("BNB", {
        "name": "BNB", "symbol": "◆", "color": "#F3BA2F", "decimals": 6,
        "networks": ["BEP20"], "network_labels": {"BEP20": "BNB Chain (BEP20)"},
    }),
    ("XMR", {
        "name": "Monero", "symbol": "ɱ", "color": "#FF6600", "decimals": 8,
        "networks": ["Monero"], "network_labels": {"Monero": "Monero"},
    }),
    ("ZEC", {
        "name": "Zcash", "symbol": "ⓩ", "color": "#F4B728", "decimals": 8,
        "networks": ["Zcash"], "network_labels": {"Zcash": "Zcash"},
    }),
    ("LTC", {
        "name": "Litecoin", "symbol": "Ł", "color": "#345D9D", "decimals": 8,
        "networks": ["Litecoin"], "network_labels": {"Litecoin": "Litecoin"},
    }),
])

NETWORKS = OrderedDict()
for _asset, _info in CRYPTO.items():
    for _net in _info["networks"]:
        NETWORKS[f"{_asset}:{_net}"] = {
            "key": f"{_asset}:{_net}",
            "asset": _asset,
            "network": _net,
            "label": f"{_asset} · {_info['network_labels'][_net]}",
            "short": f"{_asset} {_net}",
        }

WALLET_REGEX = {
    "TRC20": re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$"),
    "ERC20": re.compile(r"^0x[a-fA-F0-9]{40}$"),
    "BEP20": re.compile(r"^0x[a-fA-F0-9]{40}$"),
    "Bitcoin": re.compile(r"^(?:bc1[a-z0-9]{25,87}|[13][1-9A-HJ-NP-Za-km-z]{25,34})$"),
    "TON": re.compile(r"^(?:(?:UQ|EQ)[A-Za-z0-9_-]{46}|-?\d+:[a-fA-F0-9]{64})$"),
    "Solana": re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$"),
    "Monero": re.compile(r"^[48][0-9AB][1-9A-HJ-NP-Za-km-z]{93}$"),
    "Zcash": re.compile(r"^(?:t1[a-zA-Z0-9]{33}|t3[a-zA-Z0-9]{33}|zs1[a-z0-9]{75,})$"),
    "Litecoin": re.compile(r"^(?:ltc1[a-z0-9]{25,87}|[LM][1-9A-HJ-NP-Za-km-z]{26,33})$"),
}

TX_REGEX = {
    "TRC20": re.compile(r"^[0-9a-fA-F]{64}$"),
    "ERC20": re.compile(r"^0x[a-fA-F0-9]{64}$"),
    "BEP20": re.compile(r"^0x[a-fA-F0-9]{64}$"),
    "Bitcoin": re.compile(r"^[0-9a-fA-F]{64}$"),
    "TON": re.compile(r"^(?:[A-Za-z0-9_-]{43,44}|[0-9a-fA-F]{64})$"),
    "Solana": re.compile(r"^[1-9A-HJ-NP-Za-km-z]{64,90}$"),
    "Monero": re.compile(r"^[0-9a-fA-F]{64}$"),
    "Zcash": re.compile(r"^[0-9a-fA-F]{64}$"),
    "Litecoin": re.compile(r"^[0-9a-fA-F]{64}$"),
}

WALLET_HINTS = {
    "TRC20": "Адрес TRON начинается с T, длина 34 символа.",
    "ERC20": "Адрес Ethereum начинается с 0x, длина 42 символа.",
    "BEP20": "Адрес BNB Chain начинается с 0x, длина 42 символа.",
    "Bitcoin": "Bitcoin-адрес: bc1…, 1… или 3….",
    "TON": "TON-адрес: UQ… или EQ… либо формат 0:…",
    "Solana": "Адрес Solana: 32–44 символа base58.",
    "Monero": "Адрес Monero начинается с 4 или 8, длина 95 символов.",
    "Zcash": "Адрес Zcash: t1…, t3… или zs1….",
    "Litecoin": "Litecoin-адрес: ltc1…, L… или M….",
}

TX_HINTS = {
    "TRC20": "Хэш транзакции TRON: 64 шестнадцатеричных символа (без 0x).",
    "ERC20": "Хэш транзакции Ethereum: 0x и 64 шестнадцатеричных символа.",
    "BEP20": "Хэш транзакции BNB Chain: 0x и 64 шестнадцатеричных символа.",
    "Bitcoin": "TxID Bitcoin: 64 шестнадцатеричных символа.",
    "TON": "Хэш транзакции TON: 43–44 символа base64url или 64 hex-символа.",
    "Solana": "Подпись транзакции Solana: 64–90 символов base58.",
    "Monero": "Хэш транзакции Monero: 64 шестнадцатеричных символа.",
    "Zcash": "TxID Zcash: 64 шестнадцатеричных символа.",
    "Litecoin": "TxID Litecoin: 64 шестнадцатеричных символа.",
}

DIRECTIONS = OrderedDict([
    ("sell", {
        "label": "Продать криптовалюту", "short": "Криптовалюта → Фиат",
        "send": "crypto", "receive": "fiat",
        "description": "Вы переводите криптовалюту на адрес сервиса и получаете фиат на карту или счёт.",
    }),
    ("buy", {
        "label": "Купить криптовалюту", "short": "Фиат → Криптовалюта",
        "send": "fiat", "receive": "crypto",
        "description": "Вы оплачиваете фиат по реквизитам сервиса и получаете криптовалюту на свой кошелёк.",
    }),
    ("swap", {
        "label": "Обменять криптовалюту", "short": "Криптовалюта → Криптовалюта",
        "send": "crypto", "receive": "crypto",
        "description": "Вы переводите одну криптовалюту и получаете другую на свой кошелёк.",
    }),
])

STATUSES = OrderedDict([
    ("awaiting_address", {"label": "Ждём адрес от администратора", "short": "Ожидает адрес", "tone": "warn",
                          "client": "Администратор назначает адрес для перевода. Страница обновится автоматически."}),
    ("awaiting_requisites", {"label": "Ждём реквизиты от администратора", "short": "Ожидает реквизиты", "tone": "warn",
                             "client": "Администратор готовит реквизиты для оплаты фиата. Страница обновится автоматически."}),
    ("awaiting_tx", {"label": "Ожидает перевод криптовалюты", "short": "Ждём перевод", "tone": "wait",
                     "client": "Переведите криптовалюту по адресу из заявки и отправьте хэш транзакции."}),
    ("awaiting_fiat_payment", {"label": "Ожидает оплату фиата", "short": "Ждём оплату", "tone": "wait",
                               "client": "Оплатите фиат по реквизитам из заявки и прикрепите подтверждение."}),
    ("under_review", {"label": "На проверке", "short": "На проверке", "tone": "info",
                      "client": "Мы проверяем поступление средств. Обычно это занимает до 30 минут."}),
    ("processing", {"label": "Выплата в работе", "short": "В работе", "tone": "info",
                    "client": "Средства получены и подтверждены. Готовим выплату."}),
    ("completed", {"label": "Завершена", "short": "Завершена", "tone": "success",
                   "client": "Заявка успешно завершена."}),
    ("rejected", {"label": "Отклонена", "short": "Отклонена", "tone": "danger",
                  "client": "Заявка отклонена."}),
    ("cancelled", {"label": "Отменена", "short": "Отменена", "tone": "muted",
                   "client": "Заявка отменена."}),
])

PRE_SUBMIT_STATUSES = ("awaiting_address", "awaiting_requisites", "awaiting_tx", "awaiting_fiat_payment")
ACTIVE_STATUSES = PRE_SUBMIT_STATUSES + ("under_review", "processing")
TERMINAL_STATUSES = ("completed", "rejected", "cancelled")
ATTENTION_STATUSES = ("awaiting_address", "awaiting_requisites", "under_review")
CLIENT_WAIT_STATUSES = ("awaiting_tx", "awaiting_fiat_payment")
CRYPTO_IN_DIRECTIONS = ("sell", "swap")

STATUS_GROUPS = OrderedDict([
    ("attention", {"label": "Требуют внимания", "statuses": ATTENTION_STATUSES}),
    ("waiting", {"label": "Ждут клиента", "statuses": CLIENT_WAIT_STATUSES}),
    ("processing", {"label": "В работе", "statuses": ("processing",)}),
    ("completed", {"label": "Завершённые", "statuses": ("completed",)}),
    ("closed", {"label": "Отклонённые и отменённые", "statuses": ("rejected", "cancelled")}),
])

POPULAR_PAIRS = [
    ("USDT", "RUB"), ("USDT", "KZT"), ("BTC", "RUB"), ("BTC", "KZT"),
    ("ETH", "RUB"), ("GRAM", "RUB"), ("USDT", "BYN"), ("USDT", "UZS"),
    ("SOL", "RUB"), ("BNB", "RUB"),
]


def explorer_tx_url(asset, network, tx_hash):
    if not tx_hash:
        return ""
    net = network
    if net == "TRC20":
        return f"https://tronscan.org/#/transaction/{tx_hash}"
    if net == "ERC20":
        return f"https://etherscan.io/tx/{tx_hash}"
    if net == "BEP20":
        return f"https://bscscan.com/tx/{tx_hash}"
    if net == "Bitcoin":
        return f"https://mempool.space/tx/{tx_hash}"
    if net == "TON":
        return f"https://tonscan.org/tx/{tx_hash}"
    if net == "Solana":
        return f"https://solscan.io/tx/{tx_hash}"
    if net == "Monero":
        return f"https://xmrchain.net/tx/{tx_hash}"
    if net == "Zcash":
        return f"https://explorer.zcha.in/transactions/{tx_hash}"
    if net == "Litecoin":
        return f"https://litecoinspace.org/tx/{tx_hash}"
    return ""


def explorer_address_url(asset, network, address):
    if not address:
        return ""
    if network == "TRC20":
        return f"https://tronscan.org/#/address/{address}"
    if network == "ERC20":
        return f"https://etherscan.io/address/{address}"
    if network == "BEP20":
        return f"https://bscscan.com/address/{address}"
    if network == "Bitcoin":
        return f"https://mempool.space/address/{address}"
    if network == "TON":
        return f"https://tonscan.org/address/{address}"
    if network == "Solana":
        return f"https://solscan.io/account/{address}"
    if network == "Litecoin":
        return f"https://litecoinspace.org/address/{address}"
    return ""


def validate_wallet(network, value):
    pattern = WALLET_REGEX.get(network)
    return bool(pattern and pattern.match((value or "").strip()))


def validate_tx_hash(network, value):
    pattern = TX_REGEX.get(network)
    return bool(pattern and pattern.match((value or "").strip()))


def banks_for(fiat):
    return FIATS.get(fiat, {}).get("banks", ["Другой банк"])


def format_fee_percent(value):
    from decimal import Decimal, InvalidOperation
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        number = Decimal("0")
    text = f"{number:.4f}".rstrip("0").rstrip(".")
    return (text or "0").replace(".", ",")
