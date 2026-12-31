"""Market Intelligence module (3-hour server-cached, zero-cost):
1. Top-Down Policy / Central Bank / Leader Actions -> Theme & Stock Mapping
2. Major Global Investment Bank (Morgan Stanley, Goldman Sachs, J.P. Morgan, BofA, Citigroup) Analyst Ratings Feed
"""
from __future__ import annotations

import asyncio
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .translator import translate_titles_to_ja

_INTEL_CACHE: Dict[str, Tuple[float, Any]] = {}
_INTEL_TTL_SEC = 10800  # 3 hours server-side cache

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml,application/xml,text/xml,*/*",
}

# Policy / Macro Theme Playbook for Top-Down Mapping
POLICY_THEMES: List[Dict[str, Any]] = [
    {
        "id": "defense",
        "name": "防衛・安全保障・宇宙",
        "keywords": ["防衛", "防衛費", "国防", "安全保障", "ミサイル", "自衛隊", "NATO", "defense", "pentagon", "military", "aerospace"],
        "impact_hint": "防衛予算拡大・大統領令・安全保障強化で受注増の追い風",
        "stocks": [
            {"symbol": "7011.T", "name": "三菱重工業"},
            {"symbol": "7012.T", "name": "川崎重工業"},
            {"symbol": "7013.T", "name": "IHI"},
            {"symbol": "6701.T", "name": "NEC"},
            {"symbol": "LMT", "name": "Lockheed Martin"},
            {"symbol": "RTX", "name": "RTX Corp"},
        ],
    },
    {
        "id": "rates_banks",
        "name": "日銀・FRB・金利・金融",
        "keywords": ["日銀", "利上げ", "利下げ", "金融政策", "植田", "FRB", "FOMC", "パウエル", "金利", "国債", "財務相", "財務大臣", "rate hike", "rate cut", "fed", "boj", "treasury"],
        "impact_hint": "金利上昇は銀行・保険の利ざや改善、利下げはグロース・不動産に追い風",
        "stocks": [
            {"symbol": "8306.T", "name": "三菱UFJ FG"},
            {"symbol": "8316.T", "name": "三井住友FG"},
            {"symbol": "8411.T", "name": "みずほFG"},
            {"symbol": "8766.T", "name": "東京海上HD"},
            {"symbol": "JPM", "name": "JPMorgan Chase"},
            {"symbol": "GS", "name": "Goldman Sachs"},
        ],
    },
    {
        "id": "ai_semi",
        "name": "AI・半導体・データセンター",
        "keywords": ["半導体", "AI", "生成AI", "データセンター", "経済安保", "補助金", "チップ", "semiconductor", "chip", "chips act", "artificial intelligence"],
        "impact_hint": "国策投資・輸出規制・AIインフラ需要で半導体製造装置・GPUが中核",
        "stocks": [
            {"symbol": "8035.T", "name": "東京エレクトロン"},
            {"symbol": "6857.T", "name": "アドバンテスト"},
            {"symbol": "6146.T", "name": "ディスコ"},
            {"symbol": "NVDA", "name": "NVIDIA"},
            {"symbol": "AVGO", "name": "Broadcom"},
            {"symbol": "2330.TW", "name": "TSMC"},
        ],
    },
    {
        "id": "energy_power",
        "name": "電力・原発・エネルギー・GX",
        "keywords": ["電力", "原発", "原子力", "再エネ", "エネルギー", "原油", "LNG", "脱炭素", "GX", "nuclear", "energy", "oil", "power grid"],
        "impact_hint": "AIデータセンター電力需要＋エネルギー安保政策で電力・電線・資源に注目",
        "stocks": [
            {"symbol": "9503.T", "name": "関西電力"},
            {"symbol": "5803.T", "name": "フジクラ"},
            {"symbol": "1605.T", "name": "INPEX"},
            {"symbol": "8058.T", "name": "三菱商事"},
            {"symbol": "CEG", "name": "Constellation Energy"},
            {"symbol": "XOM", "name": "Exxon Mobil"},
        ],
    },
    {
        "id": "tariff_fx",
        "name": "関税・通商・為替介入",
        "keywords": ["関税", "通商", "為替", "円安", "円高", "介入", "貿易", "大統領令", "tariff", "trade war", "executive order", "yen", "dollar"],
        "impact_hint": "関税強化は輸出株に警戒・内需株に資金シフト、円安は自動車・商社に追い風",
        "stocks": [
            {"symbol": "7203.T", "name": "トヨタ自動車"},
            {"symbol": "6758.T", "name": "ソニーグループ"},
            {"symbol": "9983.T", "name": "ファーストリテイリング"},
            {"symbol": "3038.T", "name": "神戸物産"},
            {"symbol": "AAPL", "name": "Apple"},
        ],
    },
    {
        "id": "infra_fiscal",
        "name": "財政出動・インフラ・防災・国土強靭化",
        "keywords": ["財政", "予算", "補正予算", "減税", "インフラ", "防災", "国土強靭化", "建設", "首相", "総理", "stimulus", "infrastructure", "fiscal"],
        "impact_hint": "大型財政出動・公共投資・防災予算でゼネコン・建機・通信インフラが恩恵",
        "stocks": [
            {"symbol": "1801.T", "name": "大成建設"},
            {"symbol": "6301.T", "name": "小松製作所"},
            {"symbol": "9432.T", "name": "NTT"},
            {"symbol": "CAT", "name": "Caterpillar"},
        ],
    },
]

MAJOR_BANKS: List[Tuple[str, List[str]]] = [
    ("モルガン・スタンレー", ["モルガン・スタンレー", "モルガンスタンレー", "Morgan Stanley"]),
    ("ゴールドマン・サックス", ["ゴールドマン・サックス", "ゴールドマンサックス", "ゴールドマン", "Goldman Sachs"]),
    ("J.P.モルガン", ["JPモルガン", "J.P.モルガン", "ＪＰモルガン", "JPMorgan", "J.P. Morgan"]),
    ("バンク・オブ・アメリカ", ["バンク・オブ・アメリカ", "BofA", "Bank of America", "メリルリンチ"]),
    ("シティグループ", ["シティグループ", "シティ証券", "Citigroup", "Citibank", "Citi "]),
]

BUY_KEYWORDS = [
    "買い", "強気", "引き上げ", "引上げ", "格上げ", "新規買い", "目標株価引き上げ", "アウトパフォーム", "オーバーウェイト",
    "overweight", "buy", "upgrade", "upgrades", "outperform", "raises price target", "top pick", "bullish",
]
SELL_KEYWORDS = [
    "売り", "弱気", "引き下げ", "引下げ", "格下げ", "アンダーパフォーム", "アンダーウェイト",
    "underweight", "sell", "downgrade", "downgrades", "underperform", "cuts price target", "bearish",
]

# Common US/JP company name -> ticker quick map for headline symbol extraction
_QUICK_NAME_TO_SYM: Dict[str, str] = {
    "トヨタ": "7203.T", "ソニー": "6758.T", "任天堂": "7974.T", "三菱重工": "7011.T",
    "東京エレクトロン": "8035.T", "アドバンテスト": "6857.T", "ソフトバンク": "9984.T",
    "三菱UFJ": "8306.T", "三井住友": "8316.T", "三菱商事": "8058.T", "日立": "6501.T",
    "キーエンス": "6861.T", "ファーストリテイリング": "9983.T", "ディスコ": "6146.T",
    "フジクラ": "5803.T", "レーザーテック": "6920.T", "リクルート": "6098.T",
    "NVIDIA": "NVDA", "Nvidia": "NVDA", "Apple": "AAPL", "Microsoft": "MSFT",
    "Amazon": "AMZN", "Alphabet": "GOOGL", "Google": "GOOGL", "Meta": "META",
    "Tesla": "TSLA", "Broadcom": "AVGO", "AMD": "AMD", "Intel": "INTC",
    "TSMC": "2330.TW", "Netflix": "NFLX", "Oracle": "ORCL", "Palantir": "PLTR",
    "Eli Lilly": "LLY", "Walmart": "WMT", "Boeing": "BA", "Salesforce": "CRM",
}


async def _fetch_gnews(query: str, lang: str = "ja", gl: str = "JP", max_items: int = 12) -> List[Dict[str, str]]:
    ceid = f"{gl}:{lang}"
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl={lang}&gl={gl}&ceid={ceid}"
    try:
        async with httpx.AsyncClient(headers=_HEADERS, timeout=14.0, follow_redirects=True) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            return []
        root = ET.fromstring(resp.text)
        items: List[Dict[str, str]] = []
        for item in root.findall(".//item")[:max_items]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()
            source = (item.findtext("source") or "Google News").strip()
            pub_str = pub_raw
            if pub_raw:
                try:
                    dt = parsedate_to_datetime(pub_raw)
                    pub_str = dt.astimezone().strftime("%Y-%m-%d %H:%M")
                except Exception:
                    pub_str = pub_raw[:16]
            if title:
                items.append({"title": title, "url": link, "published_at": pub_str, "source": source})
        return items
    except Exception:
        return []


def _extract_symbol_from_title(title: str) -> Optional[str]:
    # 1. Explicit 4-digit JP stock code e.g. (7203) or ＜7203＞ or 7203.T
    m_jp = re.search(r"[（(<＜\[]\s*([1-9][0-9]{3}|[1-9][0-9]{2}[A-Z])\s*[）)>＞\]]", title)
    if m_jp:
        return f"{m_jp.group(1)}.T"
    # 2. Explicit US ticker in parentheses e.g. (NVDA) or (NASDAQ: AAPL)
    m_us = re.search(r"\((?:NASDAQ:|NYSE:)?\s*([A-Z]{2,5})\)", title)
    if m_us and m_us.group(1) not in ("CEO", "CFO", "FED", "BOJ", "ECB", "GDP", "CPI", "USA", "ETF", "IPO", "EPS"):
        return m_us.group(1)
    # 3. Quick major name lookup
    for name, sym in _QUICK_NAME_TO_SYM.items():
        if name.lower() in title.lower():
            return sym
    return None


async def get_topdown_policy_feed(force_refresh: bool = False) -> Dict[str, Any]:
    """Fetch policy/leader/central-bank headlines and map them to themes and actionable stocks."""
    now = time.time()
    if not force_refresh and "topdown" in _INTEL_CACHE:
        ts, cached = _INTEL_CACHE["topdown"]
        if now - ts < _INTEL_TTL_SEC:
            return cached

    queries = [
        ("大統領令 OR 首相 OR 財務大臣 OR 日銀 利上げ OR 防衛費 OR 関税", "ja", "JP", 14),
        ("半導体 補助金 OR 電力 原発 OR 経済対策 株", "ja", "JP", 10),
        ('"executive order" OR "Federal Reserve" OR "Bank of Japan" OR tariff OR "defense spending" stocks', "en", "US", 10),
    ]
    results = await asyncio.gather(*[_fetch_gnews(q, l, g, n) for q, l, g, n in queries], return_exceptions=True)

    raw_items: List[Dict[str, str]] = []
    seen = set()
    for r in results:
        if isinstance(r, list):
            for it in r:
                k = it["title"][:40].lower()
                if k not in seen:
                    seen.add(k)
                    raw_items.append(it)

    mapped_events: List[Dict[str, Any]] = []
    theme_counts: Dict[str, int] = {}

    for it in raw_items:
        t_low = it["title"].lower()
        matched_themes = []
        for th in POLICY_THEMES:
            if any(kw.lower() in t_low for kw in th["keywords"]):
                matched_themes.append(th)
        if not matched_themes:
            continue
        primary = matched_themes[0]
        theme_counts[primary["id"]] = theme_counts.get(primary["id"], 0) + 1
        mapped_events.append({
            "title": it["title"],
            "source": it["source"],
            "published_at": it["published_at"],
            "url": it["url"],
            "theme_id": primary["id"],
            "theme_name": primary["name"],
            "impact_hint": primary["impact_hint"],
            "related_stocks": primary["stocks"],
        })

    # Active theme summary sorted by news volume
    active_themes = []
    for th in POLICY_THEMES:
        cnt = theme_counts.get(th["id"], 0)
        active_themes.append({
            "id": th["id"],
            "name": th["name"],
            "news_count": cnt,
            "impact_hint": th["impact_hint"],
            "stocks": th["stocks"],
        })
    active_themes.sort(key=lambda x: x["news_count"], reverse=True)

    top_events = mapped_events[:18]
    if top_events:
        try:
            ja_ev = await translate_titles_to_ja([e["title"] for e in top_events])
            for e, jt in zip(top_events, ja_ev):
                if jt:
                    e["title"] = jt
        except Exception:
            pass

    out = {
        "as_of": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M"),
        "events": top_events,
        "themes": active_themes,
    }
    _INTEL_CACHE["topdown"] = (now, out)
    return out


async def get_wallst_ratings_feed(force_refresh: bool = False) -> Dict[str, Any]:
    """Fetch recent analyst buy/sell/upgrade/downgrade calls from 5 major global investment banks."""
    now = time.time()
    if not force_refresh and "ratings" in _INTEL_CACHE:
        ts, cached = _INTEL_CACHE["ratings"]
        if now - ts < _INTEL_TTL_SEC:
            return cached

    queries = [
        ("モルガン・スタンレー OR ゴールドマン・サックス OR JPモルガン 目標株価 OR レーティング OR 格上げ OR 格下げ", "ja", "JP", 15),
        ("バンク・オブ・アメリカ OR シティグループ OR シティ証券 目標株価 OR レーティング OR 買い", "ja", "JP", 12),
        ('"Morgan Stanley" OR "Goldman Sachs" OR "JPMorgan" upgrades OR downgrades OR "price target" stock', "en", "US", 15),
        ('"Bank of America" OR "Citigroup" OR "Citi" upgrades OR downgrades OR "buy rating" stock', "en", "US", 12),
    ]
    results = await asyncio.gather(*[_fetch_gnews(q, l, g, n) for q, l, g, n in queries], return_exceptions=True)

    items: List[Dict[str, Any]] = []
    seen = set()
    for r in results:
        if not isinstance(r, list):
            continue
        for it in r:
            title = it["title"]
            k = title[:42].lower()
            if k in seen:
                continue
            seen.add(k)

            t_low = title.lower()
            firm_found = None
            for firm_ja, kws in MAJOR_BANKS:
                if any(kw.lower() in t_low for kw in kws):
                    firm_found = firm_ja
                    break
            if not firm_found:
                continue

            is_buy = any(w.lower() in t_low for w in BUY_KEYWORDS)
            is_sell = any(w.lower() in t_low for w in SELL_KEYWORDS)
            action = "buy" if (is_buy and not is_sell) else ("sell" if (is_sell and not is_buy) else "neutral")
            action_label = "買い・格上げ" if action == "buy" else ("売り・格下げ" if action == "sell" else "目標株価・継続")
            sym = _extract_symbol_from_title(title)

            items.append({
                "firm": firm_found,
                "action": action,
                "action_label": action_label,
                "symbol": sym,
                "title": title,
                "source": it["source"],
                "published_at": it["published_at"],
                "url": it["url"],
            })

    items.sort(key=lambda x: x.get("published_at") or "", reverse=True)
    top_items = items[:30]
    if top_items:
        try:
            ja_rt = await translate_titles_to_ja([x["title"] for x in top_items])
            for x, jt in zip(top_items, ja_rt):
                if jt:
                    x["title"] = jt
        except Exception:
            pass

    out = {
        "as_of": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M"),
        "firms": [b[0] for b in MAJOR_BANKS],
        "items": top_items,
    }
    _INTEL_CACHE["ratings"] = (now, out)
    return out
