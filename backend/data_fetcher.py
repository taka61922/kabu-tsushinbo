"""Multi-source stock data, financials, price history, news, and optional API integrations."""
from __future__ import annotations

import asyncio
import email.utils
import math
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
import pandas as pd
import yfinance as yf

from .config import CURRENCY_SYMBOLS, RAKUTEN_MARKETS, detect_market_from_symbol, load_settings
from .market_catalog import get_catalog_entry
from .models import AnnualTrendPoint, NewsDisclosureItem, PricePoint

# Simple in-memory TTL cache to avoid hammering Yahoo Finance when user tweaks scoring/valuation settings
_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}
_CACHE_TTL_SEC = 600  # 10 minutes

POSITIVE_KEYWORDS_JA = [
    "上方修正", "最高益", "増配", "自社株買い", "自己株式", "株式分割", "増収増益",
    "黒字転換", "好決算", "過去最高", "業務提携", "資本提携", "新製品", "受注増",
    "目標株価引き上げ", "レーティング引き上げ", "通期予想引き上げ", "記念配", "特別配",
    "復配", "最高値", "上場来高値", "拡大", "堅調", "上振れ", "サプライズ",
]
NEGATIVE_KEYWORDS_JA = [
    "下方修正", "減配", "無配", "赤字転落", "最終赤字", "営業赤字", "減収減益",
    "不祥事", "不正", "行政処分", "リコール", "訴訟", "希薄化", "公募増資",
    "目標株価引き下げ", "レーティング引き下げ", "下振れ", "急落", "悪化", "低迷",
    "上場廃止", "特別損失", "減損", "業績悪化",
]
DISCLOSURE_KEYWORDS_JA = [
    "適時開示", "決算短信", "有価証券報告書", "業績予想", "配当予想", "自社株買い",
    "自己株式", "株式分割", "大量保有", "臨時報告書", "TOB", "公開買付", "IR", "決算発表",
]

POSITIVE_KEYWORDS_EN = [
    "beats", "beat", "raises guidance", "raised guidance", "upgrade", "upgraded",
    "buyback", "repurchase", "dividend hike", "raises dividend", "record revenue",
    "record profit", "strong earnings", "outperform", "breakthrough", "partnership",
    "surges", "rally", "expansion", "approval", "growth",
]
NEGATIVE_KEYWORDS_EN = [
    "misses", "miss", "cuts guidance", "lowers guidance", "downgrade", "downgraded",
    "lawsuit", "investigation", "probe", "recall", "layoffs", "loss", "slump",
    "plunge", "dividend cut", "offering", "dilution", "impairment", "weak", "warning",
    "regulatory", "fine", "scandal",
]
DISCLOSURE_KEYWORDS_EN = [
    "earnings", "10-k", "10-q", "8-k", "sec filing", "guidance", "dividend",
    "buyback", "acquisition", "merger", "quarterly results", "annual report",
]


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _extract_df_row(df: Optional[pd.DataFrame], candidates: List[str]) -> List[tuple[str, float]]:
    """Extract (year_str, value) pairs sorted oldest->newest from a yfinance financial DataFrame."""
    if df is None or df.empty:
        return []
    index_map = {str(idx).strip().lower(): idx for idx in df.index}
    matched_key = None
    for cand in candidates:
        low = cand.lower()
        if low in index_map:
            matched_key = index_map[low]
            break
    if matched_key is None:
        # partial match fallback
        for cand in candidates:
            low = cand.lower()
            for idx_low, orig in index_map.items():
                if low in idx_low:
                    matched_key = orig
                    break
            if matched_key is not None:
                break
    if matched_key is None:
        return []

    series = df.loc[matched_key]
    items: List[tuple[str, float]] = []
    for col, raw_val in series.items():
        val = _safe_float(raw_val)
        if val is None:
            continue
        if hasattr(col, "year"):
            yr = str(col.year)
        else:
            yr = str(col)[:4]
        items.append((yr, val))
    items.sort(key=lambda x: x[0])
    return items


def _fetch_yfinance_sync(symbol: str) -> Dict[str, Any]:
    """Blocking yfinance data retrieval executed in a worker thread."""
    ticker = yf.Ticker(symbol)
    try:
        info = ticker.info or {}
    except Exception:
        info = {}

    # Historical monthly data (4 years so we have 3+ complete annual cycles for seasonality)
    try:
        hist_mo = ticker.history(period="4y", interval="1mo", auto_adjust=True)
    except Exception:
        hist_mo = pd.DataFrame()

    # Recent daily data (1 year for technical averages/support levels)
    try:
        hist_1y = ticker.history(period="1y", interval="1d", auto_adjust=True)
    except Exception:
        hist_1y = pd.DataFrame()

    # If info lacks current price, populate from history
    current_price = (
        _safe_float(info.get("currentPrice"))
        or _safe_float(info.get("regularMarketPrice"))
        or _safe_float(info.get("previousClose"))
    )
    if current_price is None and not hist_1y.empty:
        current_price = _safe_float(hist_1y["Close"].dropna().iloc[-1])
    if current_price is None and not hist_mo.empty:
        current_price = _safe_float(hist_mo["Close"].dropna().iloc[-1])

    if current_price is None:
        raise ValueError(f"銘柄「{symbol}」の株価データを取得できませんでした。銘柄コードをご確認ください。")

    previous_close = _safe_float(info.get("previousClose")) or _safe_float(info.get("regularMarketPreviousClose"))
    if previous_close is None and len(hist_1y) >= 2:
        previous_close = _safe_float(hist_1y["Close"].dropna().iloc[-2])

    # Financial statements (annual)
    try:
        income_stmt = ticker.income_stmt
    except Exception:
        income_stmt = pd.DataFrame()
    try:
        balance_sheet = ticker.balance_sheet
    except Exception:
        balance_sheet = pd.DataFrame()
    try:
        cashflow = ticker.cashflow
    except Exception:
        cashflow = pd.DataFrame()

    # Extract annual trends
    rev_rows = dict(_extract_df_row(income_stmt, ["Total Revenue", "Operating Revenue", "Revenue"]))
    op_rows = dict(_extract_df_row(income_stmt, ["Operating Income", "EBIT", "Operating Profit"]))
    net_rows = dict(_extract_df_row(income_stmt, ["Net Income", "Net Income Common Stockholders"]))
    fcf_rows = dict(_extract_df_row(cashflow, ["Free Cash Flow"]))
    ocf_rows = dict(_extract_df_row(cashflow, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"]))
    int_rows = dict(_extract_df_row(income_stmt, ["Interest Expense", "Interest Expense Non Operating"]))
    equity_rows = dict(_extract_df_row(balance_sheet, ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"]))
    assets_rows = dict(_extract_df_row(balance_sheet, ["Total Assets"]))
    debt_rows = dict(_extract_df_row(balance_sheet, ["Total Debt", "Long Term Debt And Capital Lease Obligation"]))
    cash_rows = dict(_extract_df_row(balance_sheet, ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"]))

    all_years = sorted(set(rev_rows.keys()) | set(op_rows.keys()) | set(net_rows.keys()) | set(fcf_rows.keys()))
    annual_trends: List[AnnualTrendPoint] = []
    for yr in all_years[-5:]:
        rev = rev_rows.get(yr)
        op = op_rows.get(yr)
        net = net_rows.get(yr)
        fcf = fcf_rows.get(yr)
        op_margin = round((op / rev) * 100, 2) if (rev and op is not None and rev > 0) else None
        annual_trends.append(
            AnnualTrendPoint(
                year=yr,
                revenue=rev,
                operating_income=op,
                net_income=net,
                operating_margin_pct=op_margin,
                free_cash_flow=fcf,
            )
        )

    # Derived financial ratios when Yahoo info omits them (common on JP/ASEAN stocks)
    derived: Dict[str, Optional[float]] = {}
    if equity_rows and assets_rows:
        latest_eq_yr = max(equity_rows.keys())
        eq_val = equity_rows.get(latest_eq_yr)
        as_val = assets_rows.get(latest_eq_yr) or (assets_rows[max(assets_rows.keys())] if assets_rows else None)
        if eq_val is not None and as_val and as_val > 0:
            derived["equity_ratio_pct"] = round((eq_val / as_val) * 100, 2)

    if op_rows and int_rows:
        latest_op = op_rows[max(op_rows.keys())]
        latest_int = abs(int_rows[max(int_rows.keys())])
        if latest_int > 0:
            derived["interest_coverage"] = round(latest_op / latest_int, 2)

    if ocf_rows:
        derived["latest_ocf"] = ocf_rows[max(ocf_rows.keys())]
    if fcf_rows:
        derived["latest_fcf"] = fcf_rows[max(fcf_rows.keys())]
    if debt_rows:
        derived["latest_debt"] = debt_rows[max(debt_rows.keys())]
    if cash_rows:
        derived["latest_cash"] = cash_rows[max(cash_rows.keys())]
    if equity_rows:
        derived["latest_equity"] = equity_rows[max(equity_rows.keys())]

    # Revenue CAGR (up to 3 years)
    rev_sorted = sorted(rev_rows.items())
    if len(rev_sorted) >= 2:
        y0_val = rev_sorted[0][1]
        yn_val = rev_sorted[-1][1]
        span = max(1, len(rev_sorted) - 1)
        if y0_val > 0 and yn_val > 0:
            derived["revenue_cagr_pct"] = round(((yn_val / y0_val) ** (1.0 / span) - 1.0) * 100, 2)

    # Consecutive revenue & profit growth count
    rev_growth_streak = 0
    for i in range(len(rev_sorted) - 1, 0, -1):
        if rev_sorted[i][1] > rev_sorted[i - 1][1]:
            rev_growth_streak += 1
        else:
            break
    derived["rev_growth_streak"] = float(rev_growth_streak)

    # Technical indicators from 1y daily history
    tech: Dict[str, Optional[float]] = {
        "sma_50": _safe_float(info.get("fiftyDayAverage")),
        "sma_200": _safe_float(info.get("twoHundredDayAverage")),
        "high_52w": _safe_float(info.get("fiftyTwoWeekHigh")),
        "low_52w": _safe_float(info.get("fiftyTwoWeekLow")),
        "rsi_14": None,
        "volatility_annual_pct": None,
    }
    if not hist_1y.empty and "Close" in hist_1y:
        closes = hist_1y["Close"].dropna()
        if len(closes) >= 50 and tech["sma_50"] is None:
            tech["sma_50"] = round(float(closes.tail(50).mean()), 4)
        if len(closes) >= 200 and tech["sma_200"] is None:
            tech["sma_200"] = round(float(closes.tail(200).mean()), 4)
        if len(closes) >= 20:
            tech["high_52w"] = tech["high_52w"] or round(float(closes.max()), 4)
            tech["low_52w"] = tech["low_52w"] or round(float(closes.min()), 4)
            # 14-day RSI
            delta = closes.diff().dropna()
            if len(delta) >= 14:
                gain = delta.clip(lower=0).tail(14).mean()
                loss = (-delta.clip(upper=0)).tail(14).mean()
                if loss == 0:
                    tech["rsi_14"] = 100.0
                else:
                    rs = gain / loss
                    tech["rsi_14"] = round(float(100 - (100 / (1 + rs))), 1)
            daily_ret = closes.pct_change().dropna()
            if len(daily_ret) >= 20:
                tech["volatility_annual_pct"] = round(float(daily_ret.std() * math.sqrt(252) * 100), 1)

    # Monthly price series for seasonality & 3-year chart
    monthly_series: List[Dict[str, Any]] = []
    if not hist_mo.empty and "Close" in hist_mo:
        for idx, row in hist_mo.iterrows():
            c = _safe_float(row.get("Close"))
            if c is None:
                continue
            dt = idx.to_pydatetime() if hasattr(idx, "to_pydatetime") else idx
            monthly_series.append(
                {
                    "date": dt.strftime("%Y-%m-%d"),
                    "year": dt.year,
                    "month": dt.month,
                    "close": round(c, 4),
                    "volume": _safe_float(row.get("Volume")),
                }
            )

    # Yahoo Finance native news
    yf_news: List[Dict[str, Any]] = []
    try:
        raw_news = ticker.news or []
        for item in raw_news[:12]:
            content = item.get("content") if isinstance(item.get("content"), dict) else item
            title = content.get("title") or item.get("title") or ""
            if not title:
                continue
            provider = ""
            if isinstance(content.get("provider"), dict):
                provider = content["provider"].get("displayName", "Yahoo Finance")
            else:
                provider = item.get("publisher") or "Yahoo Finance"
            url = ""
            if isinstance(content.get("canonicalUrl"), dict):
                url = content["canonicalUrl"].get("url", "")
            elif isinstance(content.get("clickThroughUrl"), dict):
                url = content["clickThroughUrl"].get("url", "")
            else:
                url = item.get("link", "")
            pub_raw = content.get("pubDate") or item.get("providerPublishTime")
            pub_str = _normalize_pub_date(pub_raw)
            yf_news.append(
                {
                    "title": title,
                    "source": provider,
                    "published_at": pub_str,
                    "url": url or f"https://finance.yahoo.com/quote/{symbol}",
                }
            )
    except Exception:
        pass

    return {
        "symbol": symbol,
        "info": info,
        "current_price": current_price,
        "previous_close": previous_close,
        "annual_trends": [t.model_dump() for t in annual_trends],
        "derived": derived,
        "technical": tech,
        "monthly_series": monthly_series,
        "yf_news": yf_news,
    }


def _normalize_pub_date(val: Any) -> str:
    if not val:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
    s = str(val).strip()
    try:
        # RFC 2822 (RSS)
        parsed = email.utils.parsedate_to_datetime(s)
        return parsed.strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    try:
        # ISO 8601
        parsed = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return parsed.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return s[:16]


def classify_news_item(title: str, source: str, published_at: str, url: str, default_category: str = "news") -> NewsDisclosureItem:
    """Tag news/disclosure item with sentiment and catalyst category."""
    low = title.lower()
    matched_pos = [kw for kw in POSITIVE_KEYWORDS_JA if kw in title] + [kw for kw in POSITIVE_KEYWORDS_EN if kw in low]
    matched_neg = [kw for kw in NEGATIVE_KEYWORDS_JA if kw in title] + [kw for kw in NEGATIVE_KEYWORDS_EN if kw in low]
    matched_disc = [kw for kw in DISCLOSURE_KEYWORDS_JA if kw in title] + [kw for kw in DISCLOSURE_KEYWORDS_EN if kw in low]

    if len(matched_pos) > len(matched_neg):
        sentiment = "positive"
    elif len(matched_neg) > len(matched_pos):
        sentiment = "negative"
    else:
        sentiment = "neutral"

    category = default_category
    if default_category == "news":
        if any(k in title or k in low for k in ["配当", "増配", "減配", "自社株買い", "dividend", "buyback"]):
            category = "dividend"
        elif any(k in title or k in low for k in ["決算", "上方修正", "下方修正", "業績", "earnings", "guidance", "quarterly"]):
            category = "earnings"
        elif matched_disc:
            category = "disclosure"
        elif matched_pos or matched_neg:
            category = "catalyst"

    matched_all = list(dict.fromkeys(matched_pos + matched_neg + matched_disc))[:4]
    return NewsDisclosureItem(
        title=title,
        source=source,
        published_at=published_at,
        url=url,
        category=category,
        sentiment=sentiment,
        matched_keywords=matched_all,
    )


async def _fetch_google_news_rss(query: str, lang: str = "ja", gl: str = "JP", max_items: int = 8) -> List[NewsDisclosureItem]:
    """Fetch recent news and disclosure articles from Google News RSS (no API key needed)."""
    q_enc = urllib.parse.quote(query)
    ceid = f"{gl}:{lang}"
    url = f"https://news.google.com/rss/search?q={q_enc}&hl={lang}&gl={gl}&ceid={ceid}"
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
    items: List[NewsDisclosureItem] = []
    try:
        async with httpx.AsyncClient(timeout=5.0, headers=headers, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return items
            root = ET.fromstring(resp.text)
            for elem in root.findall(".//item")[:max_items]:
                title = (elem.findtext("title") or "").strip()
                link = (elem.findtext("link") or "").strip()
                pub = _normalize_pub_date(elem.findtext("pubDate"))
                src_el = elem.find("source")
                source = (src_el.text.strip() if src_el is not None and src_el.text else "Google News")
                # Remove trailing " - Source" from Google News titles
                if " - " in title and title.endswith(source):
                    title = title[: -(len(source) + 3)].strip()
                if title:
                    items.append(classify_news_item(title, source, pub, link))
    except Exception:
        return items
    return items


async def _fetch_jquants_enrichment(symbol: str, ds_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Optional J-Quants API enrichment for Japanese equities (official TSE statements & forecasts)."""
    refresh_token = (ds_cfg.get("jquants_refresh_token") or "").strip()
    email_addr = (ds_cfg.get("jquants_email") or "").strip()
    password = (ds_cfg.get("jquants_password") or "").strip()
    if not refresh_token and not (email_addr and password):
        return {}

    code = symbol.split(".")[0].upper()
    if not code:
        return {}

    result: Dict[str, Any] = {}
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            if not refresh_token:
                r_auth = await client.post(
                    "https://api.jquants.com/v1/token/auth_user",
                    json={"mailaddress": email_addr, "password": password},
                )
                if r_auth.status_code == 200:
                    refresh_token = r_auth.json().get("refreshToken", "")
            if not refresh_token:
                return {}

            r_id = await client.post(
                "https://api.jquants.com/v1/token/auth_refresh",
                params={"refreshtoken": refresh_token},
            )
            if r_id.status_code != 200:
                return {}
            id_token = r_id.json().get("idToken")
            if not id_token:
                return {}

            headers = {"Authorization": f"Bearer {id_token}"}
            r_fins = await client.get(
                "https://api.jquants.com/v1/fins/statements",
                params={"code": code},
                headers=headers,
            )
            if r_fins.status_code == 200:
                stmts = r_fins.json().get("statements", [])
                if stmts:
                    latest = stmts[-1]
                    result["source_used"] = "J-Quants API (東証公式決算短信)"
                    result["latest_statement"] = latest
                    disc_date = latest.get("DisclosedDate", "")
                    doc_type = latest.get("TypeOfDocument", "決算短信")
                    fc_op = latest.get("ForecastOperatingProfit")
                    title = f"【東証公式開示】{doc_type}（{disc_date}）"
                    if fc_op:
                        title += f" / 予想営業利益: {fc_op}"
                    result["disclosures"] = [
                        classify_news_item(
                            title=title,
                            source="J-Quants (東証公式)",
                            published_at=disc_date or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                            url="https://jpx-jquants.com/",
                            default_category="disclosure",
                        )
                    ]
    except Exception:
        return {}
    return result


async def _fetch_edinet_enrichment(symbol: str, ds_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Optional FSA EDINET API v2 enrichment for Japanese statutory filings."""
    api_key = (ds_cfg.get("edinet_api_key") or "").strip()
    if not api_key:
        return {}
    sec_code = symbol.split(".")[0].upper() + "0"
    disclosures: List[NewsDisclosureItem] = []
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            # Check recent business days (last 10 days) for filings matching secCode
            today = datetime.now(timezone.utc).date()
            for offset in range(0, 7):
                d_str = (today - timedelta(days=offset)).isoformat()
                resp = await client.get(
                    "https://api.edinet-fsa.go.jp/api/v2/documents.json",
                    params={"date": d_str, "type": 2, "Subscription-Key": api_key},
                )
                if resp.status_code != 200:
                    break
                docs = resp.json().get("results", []) or []
                for doc in docs:
                    if doc.get("secCode") == sec_code:
                        desc = doc.get("docDescription") or "法定開示書類"
                        doc_id = doc.get("docID", "")
                        disclosures.append(
                            classify_news_item(
                                title=f"【EDINET法定開示】{desc}",
                                source="金融庁 EDINET",
                                published_at=doc.get("submitDateTime") or d_str,
                                url=f"https://disclosure2.edinet-fsa.go.jp/WZEK0040.aspx?{doc_id}",
                                default_category="disclosure",
                            )
                        )
                if len(disclosures) >= 4:
                    break
    except Exception:
        return {}
    if disclosures:
        return {"source_used": "金融庁 EDINET API v2", "disclosures": disclosures}
    return {}


async def _fetch_finnhub_enrichment(symbol: str, ds_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Optional Finnhub API enrichment for global/US company news & analyst recommendations."""
    api_key = (ds_cfg.get("finnhub_api_key") or "").strip()
    if not api_key:
        return {}
    disclosures: List[NewsDisclosureItem] = []
    rec_trend: Optional[Dict[str, Any]] = None
    try:
        today = datetime.now(timezone.utc).date()
        frm = (today - timedelta(days=30)).isoformat()
        to = today.isoformat()
        async with httpx.AsyncClient(timeout=5.0) as client:
            r_news = await client.get(
                "https://finnhub.io/api/v1/company-news",
                params={"symbol": symbol, "from": frm, "to": to, "token": api_key},
            )
            if r_news.status_code == 200 and isinstance(r_news.json(), list):
                for item in r_news.json()[:6]:
                    headline = item.get("headline", "").strip()
                    if headline:
                        disclosures.append(
                            classify_news_item(
                                title=headline,
                                source=f"Finnhub / {item.get('source', 'News')}",
                                published_at=_normalize_pub_date(item.get("datetime")),
                                url=item.get("url", ""),
                            )
                        )
            r_rec = await client.get(
                "https://finnhub.io/api/v1/stock/recommendation",
                params={"symbol": symbol, "token": api_key},
            )
            if r_rec.status_code == 200 and isinstance(r_rec.json(), list) and r_rec.json():
                rec_trend = r_rec.json()[0]
    except Exception:
        return {}
    if disclosures or rec_trend:
        return {"source_used": "Finnhub API", "disclosures": disclosures, "rec_trend": rec_trend}
    return {}


async def test_external_api_connection(provider: str, ds_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Verify connectivity of optional external API keys configured by the user."""
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            if provider == "jquants":
                refresh_token = (ds_cfg.get("jquants_refresh_token") or "").strip()
                email_addr = (ds_cfg.get("jquants_email") or "").strip()
                password = (ds_cfg.get("jquants_password") or "").strip()
                if not refresh_token and (email_addr and password):
                    r = await client.post(
                        "https://api.jquants.com/v1/token/auth_user",
                        json={"mailaddress": email_addr, "password": password},
                    )
                    if r.status_code != 200:
                        return {"ok": False, "message": f"J-Quants認証失敗 (HTTP {r.status_code})"}
                    refresh_token = r.json().get("refreshToken", "")
                if not refresh_token:
                    return {"ok": False, "message": "リフレッシュトークンまたはメール・パスワードが未設定です"}
                r2 = await client.post(
                    "https://api.jquants.com/v1/token/auth_refresh",
                    params={"refreshtoken": refresh_token},
                )
                if r2.status_code == 200 and r2.json().get("idToken"):
                    return {"ok": True, "message": "J-Quants API 接続成功（IDトークン取得済み）"}
                return {"ok": False, "message": f"J-Quantsトークン更新失敗 (HTTP {r2.status_code})"}

            if provider == "edinet":
                key = (ds_cfg.get("edinet_api_key") or "").strip()
                if not key:
                    return {"ok": False, "message": "EDINET APIキーが未設定です"}
                today = datetime.now(timezone.utc).date().isoformat()
                r = await client.get(
                    "https://api.edinet-fsa.go.jp/api/v2/documents.json",
                    params={"date": today, "type": 1, "Subscription-Key": key},
                )
                if r.status_code == 200:
                    return {"ok": True, "message": "金融庁 EDINET API v2 接続成功"}
                return {"ok": False, "message": f"EDINET接続失敗 (HTTP {r.status_code})"}

            if provider == "finnhub":
                key = (ds_cfg.get("finnhub_api_key") or "").strip()
                if not key:
                    return {"ok": False, "message": "Finnhub APIキーが未設定です"}
                r = await client.get("https://finnhub.io/api/v1/quote", params={"symbol": "AAPL", "token": key})
                if r.status_code == 200 and r.json().get("c"):
                    return {"ok": True, "message": "Finnhub API 接続成功"}
                return {"ok": False, "message": f"Finnhub接続失敗 (HTTP {r.status_code})"}

            if provider == "alpha_vantage":
                key = (ds_cfg.get("alpha_vantage_api_key") or "").strip()
                if not key:
                    return {"ok": False, "message": "Alpha Vantage APIキーが未設定です"}
                r = await client.get(
                    "https://www.alphavantage.co/query",
                    params={"function": "GLOBAL_QUOTE", "symbol": "IBM", "apikey": key},
                )
                if r.status_code == 200 and "Error Message" not in r.text and "Invalid API call" not in r.text:
                    return {"ok": True, "message": "Alpha Vantage API 接続成功"}
                return {"ok": False, "message": f"Alpha Vantage接続失敗 (HTTP {r.status_code})"}

            return {"ok": False, "message": f"未対応のプロバイダー: {provider}"}
    except Exception as exc:
        return {"ok": False, "message": f"接続エラー: {exc}"}


async def fetch_stock_bundle(
    symbol: str,
    force_refresh: bool = False,
    settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fetch complete stock market, financial, history, and news/disclosure bundle."""
    sym = symbol.upper().strip()
    eff_settings = settings if settings is not None else load_settings()
    ds_cfg = eff_settings.get("data_sources", {})
    has_custom_api = any(
        bool((ds_cfg.get(k) or "").strip())
        for k in ("jquants_refresh_token", "jquants_email", "edinet_api_key", "finnhub_api_key", "alpha_vantage_api_key")
    )
    cache_key = sym if not has_custom_api else f"{sym}::custom"
    now = time.time()
    if not force_refresh and not has_custom_api and cache_key in _CACHE:
        ts, cached = _CACHE[cache_key]
        if now - ts < _CACHE_TTL_SEC:
            return cached

    # 1. Core yfinance fetch in worker thread
    core = await asyncio.to_thread(_fetch_yfinance_sync, sym)
    info = core["info"]
    catalog_entry = get_catalog_entry(sym)

    exchange = info.get("exchange") or info.get("fullExchangeName")
    market = catalog_entry["market"] if catalog_entry else detect_market_from_symbol(sym, exchange)
    market_meta = RAKUTEN_MARKETS.get(market, RAKUTEN_MARKETS["US"])

    name_en = info.get("longName") or info.get("shortName") or (catalog_entry["name_en"] if catalog_entry else sym)
    name_ja = catalog_entry["name"] if catalog_entry else name_en
    currency = info.get("currency") or market_meta["currency"]
    currency_symbol = CURRENCY_SYMBOLS.get(currency, market_meta["currency_symbol"])

    data_sources_used = ["Yahoo Finance (株価・財務・指標)"]
    news_items: List[NewsDisclosureItem] = []

    if ds_cfg.get("use_yahoo_news", True):
        for n in core.get("yf_news", []):
            news_items.append(classify_news_item(n["title"], n["source"], n["published_at"], n["url"]))

    # 2. Parallel async enrichment: Google News RSS + optional J-Quants / EDINET / Finnhub
    tasks: List[Any] = []
    if ds_cfg.get("use_google_news", True):
        if market == "JP":
            code_num = sym.split(".")[0]
            q_ja = f'"{name_ja}" OR "{code_num}" 株 OR 決算 OR 適時開示'
            tasks.append(_fetch_google_news_rss(q_ja, lang="ja", gl="JP", max_items=10))
        else:
            # Fetch Japanese news if known Japanese name exists + English news
            q_en = f'"{name_en}" OR {sym} stock OR earnings'
            tasks.append(_fetch_google_news_rss(q_en, lang="en", gl=market_meta["news_gl"], max_items=8))
            if catalog_entry and catalog_entry["name"] != name_en:
                base_ja = catalog_entry["name"].split("(")[0].strip()
                tasks.append(_fetch_google_news_rss(f'"{base_ja}" 株 OR 決算', lang="ja", gl="JP", max_items=5))

    if market == "JP":
        tasks.append(_fetch_jquants_enrichment(sym, ds_cfg))
        tasks.append(_fetch_edinet_enrichment(sym, ds_cfg))
    tasks.append(_fetch_finnhub_enrichment(sym, ds_cfg))

    enrichment_results = await asyncio.gather(*tasks, return_exceptions=True)
    extra_meta: Dict[str, Any] = {}
    google_news_added = False

    for res in enrichment_results:
        if isinstance(res, Exception) or not res:
            continue
        if isinstance(res, list):
            if res:
                google_news_added = True
                news_items.extend(res)
        elif isinstance(res, dict):
            if res.get("source_used"):
                data_sources_used.append(res["source_used"])
            if res.get("disclosures"):
                news_items = list(res["disclosures"]) + news_items
            if res.get("rec_trend"):
                extra_meta["finnhub_rec_trend"] = res["rec_trend"]
            if res.get("latest_statement"):
                extra_meta["jquants_statement"] = res["latest_statement"]

    if google_news_added:
        data_sources_used.append("Google News RSS (ニュース・適時開示話題)")

    # Deduplicate news by normalized title
    dedup_news: List[NewsDisclosureItem] = []
    seen_titles: set[str] = set()
    for item in news_items:
        key = item.title.strip().lower()[:48]
        if key in seen_titles:
            continue
        seen_titles.add(key)
        dedup_news.append(item)

    bundle = {
        "symbol": sym,
        "name": name_ja,
        "name_en": name_en,
        "market": market,
        "market_label": (catalog_entry["market_label"] if (catalog_entry and catalog_entry.get("market_label")) else market_meta["label"]),
        "rakuten_category": market_meta["rakuten_category"],
        "flag": market_meta["flag"],
        "exchange": exchange or market_meta["exchanges"][0],
        "sector": (catalog_entry["sector"] if (market == "JP" and catalog_entry and catalog_entry.get("sector")) else None) or info.get("sector") or (catalog_entry["sector"] if catalog_entry else None),
        "industry": info.get("industry"),
        "currency": currency,
        "currency_symbol": currency_symbol,
        "current_price": core["current_price"],
        "previous_close": core["previous_close"],
        "info": info,
        "derived": core["derived"],
        "technical": core["technical"],
        "annual_trends": core["annual_trends"],
        "monthly_series": core["monthly_series"],
        "news_disclosures": [n.model_dump() for n in dedup_news[:18]],
        "data_sources_used": data_sources_used,
        "extra_meta": extra_meta,
    }
    if not has_custom_api:
        _CACHE[cache_key] = (now, bundle)
    return bundle
