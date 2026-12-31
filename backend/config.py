"""Configuration, global equity market definitions, presets, and persisted settings."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_PATH = DATA_DIR / "settings.json"
WATCHLIST_PATH = DATA_DIR / "watchlist.json"

# グローバル主要株式市場定義（特定の証券会社に限定せず世界中の上場株式に対応）
GLOBAL_MARKETS: Dict[str, Dict[str, Any]] = {
    "JP": {
        "code": "JP",
        "label": "日本株（東証・地方市場）",
        "short_label": "日本",
        "region": "JP",
        "suffixes": [".T", ".S", ".F", ".N"],
        "default_suffix": ".T",
        "currency": "JPY",
        "currency_symbol": "¥",
        "exchanges": ["JPX", "TYO", "TSE", "FKA", "SAP", "NGO"],
        "flag": "🇯🇵",
        "rakuten_category": "日本株式",
        "news_lang": "ja",
        "news_gl": "JP",
    },
    "US": {
        "code": "US",
        "label": "米国株（NYSE / NASDAQ / AMEX）",
        "short_label": "米国",
        "region": "US",
        "suffixes": [""],
        "default_suffix": "",
        "currency": "USD",
        "currency_symbol": "$",
        "exchanges": ["NMS", "NYQ", "NGM", "NCM", "ASE", "PCX", "BTS", "NAS", "NYSE", "NASDAQ", "PNK", "OTC"],
        "flag": "🇺🇸",
        "rakuten_category": "米国株式",
        "news_lang": "en",
        "news_gl": "US",
    },
    "HK": {
        "code": "HK",
        "label": "中国・香港株（HKEX / 上海 / 深セン）",
        "short_label": "中国・香港",
        "region": "ASIA",
        "suffixes": [".HK", ".SS", ".SZ"],
        "default_suffix": ".HK",
        "currency": "HKD",
        "currency_symbol": "HK$",
        "exchanges": ["HKG", "HKSE", "SHH", "SHZ"],
        "flag": "🇭🇰",
        "rakuten_category": "中国・香港株",
        "news_lang": "en",
        "news_gl": "HK",
    },
    "TW": {
        "code": "TW",
        "label": "台湾株（TWSE / TPEx）",
        "short_label": "台湾",
        "region": "ASIA",
        "suffixes": [".TW", ".TWO"],
        "default_suffix": ".TW",
        "currency": "TWD",
        "currency_symbol": "NT$",
        "exchanges": ["TAI", "TWO"],
        "flag": "🇹🇼",
        "rakuten_category": "台湾株式",
        "news_lang": "en",
        "news_gl": "TW",
    },
    "KR": {
        "code": "KR",
        "label": "韓国株（KRX / KOSDAQ）",
        "short_label": "韓国",
        "region": "ASIA",
        "suffixes": [".KS", ".KQ"],
        "default_suffix": ".KS",
        "currency": "KRW",
        "currency_symbol": "₩",
        "exchanges": ["KSC", "KOE"],
        "flag": "🇰🇷",
        "rakuten_category": "韓国株式",
        "news_lang": "en",
        "news_gl": "KR",
    },
    "IN": {
        "code": "IN",
        "label": "インド株（NSE / BSE）",
        "short_label": "インド",
        "region": "ASIA",
        "suffixes": [".NS", ".BO"],
        "default_suffix": ".NS",
        "currency": "INR",
        "currency_symbol": "₹",
        "exchanges": ["NSI", "BSE"],
        "flag": "🇮🇳",
        "rakuten_category": "インド株式",
        "news_lang": "en",
        "news_gl": "IN",
    },
    "SG": {
        "code": "SG",
        "label": "シンガポール株（SGX）",
        "short_label": "シンガポール",
        "region": "ASIA",
        "suffixes": [".SI"],
        "default_suffix": ".SI",
        "currency": "SGD",
        "currency_symbol": "S$",
        "exchanges": ["SES", "SGX"],
        "flag": "🇸🇬",
        "rakuten_category": "東南アジア株",
        "news_lang": "en",
        "news_gl": "SG",
    },
    "TH": {
        "code": "TH",
        "label": "タイ株（SET）",
        "short_label": "タイ",
        "region": "ASIA",
        "suffixes": [".BK"],
        "default_suffix": ".BK",
        "currency": "THB",
        "currency_symbol": "฿",
        "exchanges": ["SET"],
        "flag": "🇹🇭",
        "rakuten_category": "東南アジア株",
        "news_lang": "en",
        "news_gl": "TH",
    },
    "MY": {
        "code": "MY",
        "label": "マレーシア株（Bursa）",
        "short_label": "マレーシア",
        "region": "ASIA",
        "suffixes": [".KL"],
        "default_suffix": ".KL",
        "currency": "MYR",
        "currency_symbol": "RM",
        "exchanges": ["KLS"],
        "flag": "🇲🇾",
        "rakuten_category": "東南アジア株",
        "news_lang": "en",
        "news_gl": "MY",
    },
    "ID": {
        "code": "ID",
        "label": "インドネシア株（IDX）",
        "short_label": "インドネシア",
        "region": "ASIA",
        "suffixes": [".JK"],
        "default_suffix": ".JK",
        "currency": "IDR",
        "currency_symbol": "Rp",
        "exchanges": ["JKT"],
        "flag": "🇮🇩",
        "rakuten_category": "東南アジア株",
        "news_lang": "en",
        "news_gl": "ID",
    },
    "VN": {
        "code": "VN",
        "label": "ベトナム株（HOSE / HNX）",
        "short_label": "ベトナム",
        "region": "ASIA",
        "suffixes": [".VN"],
        "default_suffix": ".VN",
        "currency": "VND",
        "currency_symbol": "₫",
        "exchanges": ["VNM"],
        "flag": "🇻🇳",
        "rakuten_category": "東南アジア株",
        "news_lang": "en",
        "news_gl": "VN",
    },
    "EU": {
        "code": "EU",
        "label": "欧州株（英国・独・仏・蘭・スイス・北欧等）",
        "short_label": "欧州",
        "region": "EU",
        "suffixes": [".L", ".DE", ".F", ".PA", ".AS", ".SW", ".MI", ".MC", ".ST", ".CO", ".HE", ".OL", ".BR", ".VI", ".LS", ".IR"],
        "default_suffix": ".DE",
        "currency": "EUR",
        "currency_symbol": "€",
        "exchanges": ["LSE", "GER", "FRA", "PAR", "AMS", "EBS", "MIL", "MCE", "STO", "CPH", "HEL", "OSL", "BRU"],
        "flag": "🇪🇺",
        "rakuten_category": "欧州株式",
        "news_lang": "en",
        "news_gl": "GB",
    },
    "AU": {
        "code": "AU",
        "label": "オーストラリア株（ASX）",
        "short_label": "豪州",
        "region": "GLOBAL",
        "suffixes": [".AX"],
        "default_suffix": ".AX",
        "currency": "AUD",
        "currency_symbol": "A$",
        "exchanges": ["ASX"],
        "flag": "🇦🇺",
        "rakuten_category": "オセアニア株",
        "news_lang": "en",
        "news_gl": "AU",
    },
    "CA": {
        "code": "CA",
        "label": "カナダ株（TSX / TSXV）",
        "short_label": "カナダ",
        "region": "GLOBAL",
        "suffixes": [".TO", ".V"],
        "default_suffix": ".TO",
        "currency": "CAD",
        "currency_symbol": "C$",
        "exchanges": ["TOR", "VAN"],
        "flag": "🇨🇦",
        "rakuten_category": "北米（カナダ）株",
        "news_lang": "en",
        "news_gl": "CA",
    },
    "GLOBAL": {
        "code": "GLOBAL",
        "label": "その他海外市場（グローバル）",
        "short_label": "その他海外",
        "region": "GLOBAL",
        "suffixes": [".SA", ".MX", ".NZ", ".PS", ".JO", ".TA", ".SR"],
        "default_suffix": "",
        "currency": "USD",
        "currency_symbol": "$",
        "exchanges": ["SAO", "MEX", "NZE", "PHS", "JNB", "TLV", "SAU"],
        "flag": "🌍",
        "rakuten_category": "グローバル株式",
        "news_lang": "en",
        "news_gl": "US",
    },
}

# Backward-compatible alias
RAKUTEN_MARKETS = GLOBAL_MARKETS

CURRENCY_SYMBOLS: Dict[str, str] = {
    "JPY": "¥",
    "USD": "$",
    "HKD": "HK$",
    "CNY": "CN¥",
    "CNH": "CN¥",
    "SGD": "S$",
    "THB": "฿",
    "MYR": "RM",
    "IDR": "Rp",
    "VND": "₫",
    "PHP": "₱",
    "EUR": "€",
    "GBP": "£",
    "GBp": "GBp ",
    "GBX": "GBp ",
    "CHF": "CHF ",
    "SEK": "kr ",
    "DKK": "kr ",
    "NOK": "kr ",
    "AUD": "A$",
    "NZD": "NZ$",
    "CAD": "C$",
    "INR": "₹",
    "KRW": "₩",
    "TWD": "NT$",
    "BRL": "R$",
    "MXN": "MX$",
    "ZAR": "R ",
}

STYLE_PRESETS: Dict[str, Dict[str, Any]] = {
    "balanced": {
        "id": "balanced",
        "name": "バランス型（標準）",
        "description": "業績・財務・割安度・変化の4軸を均等に評価する王道設定",
        "weights": {"earnings": 30, "financial": 25, "valuation": 25, "disclosure": 20},
        "target_per_jp": 15.0,
        "target_per_us": 22.0,
        "target_per_asia": 16.0,
        "target_pbr": 1.5,
        "target_roe": 12.0,
        "target_dividend_yield": 3.5,
        "margin_of_safety_pct": 15.0,
        "dcf_discount_rate": 8.5,
        "dcf_terminal_growth": 2.0,
    },
    "value": {
        "id": "value",
        "name": "バリュー割安重視",
        "description": "低PER・低PBR・財務健全性・安全域を厳格に重視する設定",
        "weights": {"earnings": 20, "financial": 30, "valuation": 35, "disclosure": 15},
        "target_per_jp": 12.0,
        "target_per_us": 16.0,
        "target_per_asia": 12.0,
        "target_pbr": 1.0,
        "target_roe": 10.0,
        "target_dividend_yield": 4.0,
        "margin_of_safety_pct": 25.0,
        "dcf_discount_rate": 9.5,
        "dcf_terminal_growth": 1.5,
    },
    "growth": {
        "id": "growth",
        "name": "グロース成長重視",
        "description": "売上・EPS成長率、高ROE、ポジティブカタリストを重視する設定",
        "weights": {"earnings": 40, "financial": 15, "valuation": 15, "disclosure": 30},
        "target_per_jp": 22.0,
        "target_per_us": 30.0,
        "target_per_asia": 22.0,
        "target_pbr": 3.0,
        "target_roe": 18.0,
        "target_dividend_yield": 1.0,
        "margin_of_safety_pct": 10.0,
        "dcf_discount_rate": 8.0,
        "dcf_terminal_growth": 3.0,
    },
    "dividend": {
        "id": "dividend",
        "name": "高配当・インカム重視",
        "description": "配当利回り・財務の安全性・安定収益力を最優先する設定",
        "weights": {"earnings": 25, "financial": 35, "valuation": 25, "disclosure": 15},
        "target_per_jp": 14.0,
        "target_per_us": 18.0,
        "target_per_asia": 14.0,
        "target_pbr": 1.2,
        "target_roe": 10.0,
        "target_dividend_yield": 4.5,
        "margin_of_safety_pct": 15.0,
        "dcf_discount_rate": 8.0,
        "dcf_terminal_growth": 1.5,
    },
    "turnaround": {
        "id": "turnaround",
        "name": "変化点・ターンアラウンド（四季報プロ流）",
        "description": "黒字転換・業績急回復・前向きカタリストなど『悪いものが良くなる変化』を重視",
        "weights": {"earnings": 35, "financial": 10, "valuation": 20, "disclosure": 35},
        "target_per_jp": 18.0,
        "target_per_us": 24.0,
        "target_per_asia": 18.0,
        "target_pbr": 1.8,
        "target_roe": 12.0,
        "target_dividend_yield": 2.0,
        "margin_of_safety_pct": 15.0,
        "dcf_discount_rate": 9.0,
        "dcf_terminal_growth": 2.5,
    },
}

DEFAULT_SETTINGS: Dict[str, Any] = {
    "preset": "balanced",
    "weights": {
        "earnings": 30,
        "financial": 25,
        "valuation": 25,
        "disclosure": 20,
    },
    "valuation_rules": {
        "target_per_jp": 15.0,
        "target_per_us": 22.0,
        "target_per_asia": 16.0,
        "target_pbr": 1.5,
        "target_roe": 12.0,
        "target_dividend_yield": 3.5,
        "margin_of_safety_pct": 15.0,
        "dcf_discount_rate": 8.5,
        "dcf_terminal_growth": 2.0,
        "enable_dcf": True,
        "enable_per_model": True,
        "enable_pbr_roe_model": True,
        "enable_graham_model": True,
        "enable_dividend_model": True,
        "enable_analyst_model": True,
    },
    "seasonality_rules": {
        "correlation_threshold": 0.45,
        "direction_match_threshold": 66.7,
        "mode": "hybrid",  # hybrid | return | level
        "min_years_matching": 2,
    },
    "data_sources": {
        "use_google_news": True,
        "use_yahoo_news": True,
        "jquants_api_key": "",
        "jquants_refresh_token": "",
        "jquants_email": "",
        "jquants_password": "",
        "edinet_api_key": "",
        "finnhub_api_key": "",
        "alpha_vantage_api_key": "",
        "gemini_api_key": "",
    },
    "ai_features": {
        "enabled": True,
        "model": "gemini-3.5-flash-lite",
        "enable_shikiho_comment": True,
        "enable_news_digest": True,
        "enable_portfolio_review": True,
        "enable_ir_summary": True,
        "enable_chart_analysis": True,
        "enable_macro_fundamental": True,
        "usd_jpy_rate": 155.0,
    },
    "ui": {
        "theme": "editorial",  # editorial | night
        "default_market": "ALL",
        "show_model_formulas": True,
    },
}

DEFAULT_WATCHLIST: List[Dict[str, str]] = [
    {"symbol": "7203.T", "name": "トヨタ自動車", "market": "JP"},
    {"symbol": "7974.T", "name": "任天堂", "market": "JP"},
    {"symbol": "8058.T", "name": "三菱商事", "market": "JP"},
    {"symbol": "NVDA", "name": "エヌビディア (NVIDIA)", "market": "US"},
    {"symbol": "AAPL", "name": "アップル (Apple)", "market": "US"},
    {"symbol": "0700.HK", "name": "テンセント (騰訊控股)", "market": "HK"},
    {"symbol": "2330.TW", "name": "TSMC (台湾積体電路製造)", "market": "TW"},
    {"symbol": "ASML.AS", "name": "ASMLホールディング", "market": "EU"},
]


def detect_market_from_symbol(symbol: str, exchange: str | None = None) -> str:
    """Detect global market code from ticker suffix or exchange code."""
    s = symbol.upper().strip()
    if s.endswith((".T", ".S", ".N")):
        return "JP"
    if s.endswith(".F"):
        # .F can be Frankfurt (FRA) or Fukuoka (FKA)
        if exchange and exchange.upper() == "FKA":
            return "JP"
        return "EU"
    if s.endswith((".HK", ".SS", ".SZ")):
        return "HK"
    if s.endswith((".TW", ".TWO")):
        return "TW"
    if s.endswith((".KS", ".KQ")):
        return "KR"
    if s.endswith((".NS", ".BO")):
        return "IN"
    if s.endswith(".SI"):
        return "SG"
    if s.endswith(".BK"):
        return "TH"
    if s.endswith(".KL"):
        return "MY"
    if s.endswith(".JK"):
        return "ID"
    if s.endswith(".VN"):
        return "VN"
    if s.endswith((".L", ".DE", ".PA", ".AS", ".SW", ".MI", ".MC", ".ST", ".CO", ".HE", ".OL", ".BR", ".VI", ".LS", ".IR")):
        return "EU"
    if s.endswith(".AX"):
        return "AU"
    if s.endswith((".TO", ".V")):
        return "CA"
    if "." in s:
        return "GLOBAL"
    if exchange:
        ex = exchange.upper()
        for m_code, meta in GLOBAL_MARKETS.items():
            if ex in meta["exchanges"]:
                return m_code
    return "US"


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = v
    return result


def load_settings() -> Dict[str, Any]:
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            return _deep_merge(DEFAULT_SETTINGS, saved)
        except Exception:
            pass
    return _deep_merge(DEFAULT_SETTINGS, {})


def save_settings(new_settings: Dict[str, Any]) -> Dict[str, Any]:
    current = load_settings()
    merged = _deep_merge(current, new_settings)
    SETTINGS_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


def mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 6:
        return "*" * len(val)
    return val[:3] + "*" * (len(val) - 5) + val[-2:]


def get_public_settings() -> Dict[str, Any]:
    """Return settings with API keys masked for frontend display."""
    s = load_settings()
    ds = dict(s.get("data_sources", {}))
    secret_fields = [
        "jquants_api_key",
        "jquants_refresh_token",
        "jquants_password",
        "edinet_api_key",
        "finnhub_api_key",
        "alpha_vantage_api_key",
        "gemini_api_key",
    ]
    configured_flags = {}
    for f in secret_fields:
        raw = ds.get(f, "")
        configured_flags[f"{f}_set"] = bool(raw)
        ds[f] = mask_secret(raw) if raw else ""
    s["data_sources"] = ds
    s["data_source_status"] = configured_flags
    return s


def load_watchlist() -> List[Dict[str, str]]:
    if WATCHLIST_PATH.exists():
        try:
            data = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return list(DEFAULT_WATCHLIST)


def save_watchlist(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    WATCHLIST_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return items
