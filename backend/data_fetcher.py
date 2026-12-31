"""Multi-source stock data, financials, price history, news, and optional API integrations.

Uses pure async httpx clients against Yahoo Finance v8 Chart, v10 quoteSummary,
fundamentals-timeseries, and Search News APIs (zero curl_cffi / SQLite cache dependency),
making it fast and reliable on serverless containers such as Google Cloud Run.
"""
from __future__ import annotations

import asyncio
import email.utils
import logging
import math
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
import numpy as np

from .config import CURRENCY_SYMBOLS, RAKUTEN_MARKETS, detect_market_from_symbol, load_settings
from .market_catalog import get_catalog_entry
from .models import AnnualTrendPoint, NewsDisclosureItem
from .translator import translate_titles_to_ja

logger = logging.getLogger("kabu-tsushinbo.fetcher")

# Server-side 3-hour TTL cache (max 8 refreshes/day per symbol) to avoid upstream load
_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}
_CACHE_TTL_SEC = 10800  # 3 hours (8x/day)

# Cached Yahoo Finance cookie + crumb for v10 quoteSummary
_YF_SESSION_LOCK = asyncio.Lock()
_YF_COOKIES: Dict[str, str] = {}
_YF_CRUMB: str = ""
_YF_CRUMB_TS: float = 0.0
_YF_CRUMB_TTL_SEC = 1800  # 30 minutes

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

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
    if isinstance(val, dict):
        val = val.get("raw")
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _raw_val(obj: Optional[Dict[str, Any]], key: str) -> Any:
    if not isinstance(obj, dict):
        return None
    v = obj.get(key)
    if isinstance(v, dict) and "raw" in v:
        return v.get("raw")
    return v


async def _ensure_yahoo_crumb(force: bool = False) -> tuple[Dict[str, str], str]:
    """Acquire and cache Yahoo Finance cookie + crumb using pure httpx."""
    global _YF_COOKIES, _YF_CRUMB, _YF_CRUMB_TS
    now = time.time()
    if not force and _YF_CRUMB and (now - _YF_CRUMB_TS) < _YF_CRUMB_TTL_SEC:
        return dict(_YF_COOKIES), _YF_CRUMB

    async with _YF_SESSION_LOCK:
        now = time.time()
        if not force and _YF_CRUMB and (now - _YF_CRUMB_TS) < _YF_CRUMB_TTL_SEC:
            return dict(_YF_COOKIES), _YF_CRUMB

        async with httpx.AsyncClient(timeout=10.0, headers=BROWSER_HEADERS, follow_redirects=True) as client:
            for seed_url in ("https://fc.yahoo.com", "https://finance.yahoo.com"):
                try:
                    await client.get(seed_url)
                    if client.cookies:
                        break
                except Exception:
                    continue

            for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
                try:
                    r = await client.get(f"https://{host}/v1/test/getcrumb")
                    if r.status_code == 200 and r.text.strip() and "Too Many Requests" not in r.text:
                        _YF_COOKIES = dict(client.cookies)
                        _YF_CRUMB = r.text.strip()
                        _YF_CRUMB_TS = time.time()
                        return dict(_YF_COOKIES), _YF_CRUMB
                except Exception as exc:
                    logger.warning("Failed to fetch Yahoo crumb from %s: %s", host, exc)

    return dict(_YF_COOKIES), _YF_CRUMB


async def _fetch_chart(client: httpx.AsyncClient, symbol: str, range_str: str, interval: str) -> Dict[str, Any]:
    """Fetch Yahoo Finance v8 chart JSON with query1/query2 failover."""
    sym_enc = urllib.parse.quote(symbol, safe="")
    last_err = ""
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        url = f"https://{host}/v8/finance/chart/{sym_enc}"
        try:
            r = await client.get(url, params={"range": range_str, "interval": interval, "includePrePost": "false"})
            if r.status_code == 200:
                data = r.json()
                res = (data.get("chart") or {}).get("result") or []
                if res:
                    return res[0]
            last_err = f"HTTP {r.status_code}"
        except Exception as exc:
            last_err = str(exc)
    logger.warning("Chart fetch failed for %s (%s/%s): %s", symbol, range_str, interval, last_err)
    return {}


async def _fetch_quote_summary(symbol: str) -> Dict[str, Any]:
    """Fetch Yahoo Finance v10 quoteSummary with cookie/crumb auth and auto-refresh on 401/403."""
    modules = "price,summaryDetail,defaultKeyStatistics,financialData,assetProfile,recommendationTrend"
    sym_enc = urllib.parse.quote(symbol, safe="")

    for attempt in range(2):
        cookies, crumb = await _ensure_yahoo_crumb(force=(attempt > 0))
        if not crumb:
            continue
        async with httpx.AsyncClient(
            timeout=10.0, headers=BROWSER_HEADERS, cookies=cookies, follow_redirects=True
        ) as client:
            for host in ("query2.finance.yahoo.com", "query1.finance.yahoo.com"):
                try:
                    r = await client.get(
                        f"https://{host}/v10/finance/quoteSummary/{sym_enc}",
                        params={"modules": modules, "crumb": crumb},
                    )
                    if r.status_code == 200:
                        res = (r.json().get("quoteSummary") or {}).get("result") or []
                        if res:
                            return res[0]
                    elif r.status_code in (401, 403):
                        logger.warning("Yahoo quoteSummary %s auth expired (%s), refreshing crumb", symbol, r.status_code)
                        break
                    else:
                        logger.warning("Yahoo quoteSummary %s returned HTTP %s on %s", symbol, r.status_code, host)
                except Exception as exc:
                    logger.warning("Yahoo quoteSummary %s error on %s: %s", symbol, host, exc)
    return {}


async def _fetch_fundamentals_timeseries(client: httpx.AsyncClient, symbol: str) -> Dict[str, Dict[str, float]]:
    """Fetch 4-5 years of annual financials from Yahoo fundamentals-timeseries (no crumb required)."""
    sym_enc = urllib.parse.quote(symbol, safe="")
    types = ",".join([
        "annualTotalRevenue",
        "annualOperatingRevenue",
        "annualOperatingIncome",
        "annualEBIT",
        "annualNetIncome",
        "annualFreeCashFlow",
        "annualOperatingCashFlow",
        "annualStockholdersEquity",
        "annualCommonStockEquity",
        "annualTotalAssets",
        "annualTotalDebt",
        "annualCashAndCashEquivalents",
        "annualInterestExpense",
    ])
    now = int(time.time())
    p1 = now - 5 * 365 * 86400
    parsed: Dict[str, Dict[str, float]] = {}

    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        try:
            r = await client.get(
                f"https://{host}/ws/fundamentals-timeseries/v1/finance/timeseries/{sym_enc}",
                params={"type": types, "period1": p1, "period2": now},
            )
            if r.status_code == 200:
                results = (r.json().get("timeseries") or {}).get("result") or []
                for item in results:
                    meta_types = (item.get("meta") or {}).get("type") or []
                    if not meta_types:
                        continue
                    t_name = meta_types[0]
                    yr_map: Dict[str, float] = {}
                    for entry in item.get(t_name) or []:
                        if not isinstance(entry, dict):
                            continue
                        yr = str(entry.get("asOfDate") or "")[:4]
                        val = _safe_float(entry.get("reportedValue"))
                        if yr and val is not None:
                            yr_map[yr] = val
                    if yr_map:
                        parsed[t_name] = yr_map
                return parsed
        except Exception as exc:
            logger.warning("fundamentals-timeseries error for %s on %s: %s", symbol, host, exc)
    return parsed


async def _fetch_yahoo_search_news(client: httpx.AsyncClient, symbol: str) -> List[Dict[str, Any]]:
    """Fetch recent Yahoo Finance news articles via search endpoint (no crumb needed)."""
    out: List[Dict[str, Any]] = []
    try:
        r = await client.get(
            "https://query2.finance.yahoo.com/v1/finance/search",
            params={"q": symbol, "quotesCount": 0, "newsCount": 10},
        )
        if r.status_code != 200:
            return out
        for item in r.json().get("news", [])[:10]:
            title = (item.get("title") or "").strip()
            if not title:
                continue
            out.append(
                {
                    "title": title,
                    "source": item.get("publisher") or "Yahoo Finance",
                    "published_at": _normalize_pub_date(item.get("providerPublishTime")),
                    "url": item.get("link") or f"https://finance.yahoo.com/quote/{symbol}",
                }
            )
    except Exception as exc:
        logger.warning("Yahoo search news failed for %s: %s", symbol, exc)
    return out


async def _fetch_yahoo_core_async(symbol: str) -> Dict[str, Any]:
    """Fetch complete price, history, fundamentals, and news from Yahoo Finance via pure async httpx."""
    async with httpx.AsyncClient(timeout=12.0, headers=BROWSER_HEADERS, follow_redirects=True) as client:
        chart_4y, chart_1y, qs, ts_map, yf_news = await asyncio.gather(
            _fetch_chart(client, symbol, "4y", "1mo"),
            _fetch_chart(client, symbol, "1y", "1d"),
            _fetch_quote_summary(symbol),
            _fetch_fundamentals_timeseries(client, symbol),
            _fetch_yahoo_search_news(client, symbol),
        )

    # Assemble unified `info` dictionary compatible with scoring_engine & valuation_engine
    price_mod = qs.get("price") or {}
    sd_mod = qs.get("summaryDetail") or {}
    ks_mod = qs.get("defaultKeyStatistics") or {}
    fd_mod = qs.get("financialData") or {}
    ap_mod = qs.get("assetProfile") or {}
    chart_meta = chart_1y.get("meta") or chart_4y.get("meta") or {}

    info: Dict[str, Any] = {
        "longName": _raw_val(price_mod, "longName") or chart_meta.get("longName"),
        "shortName": _raw_val(price_mod, "shortName") or chart_meta.get("shortName"),
        "exchange": _raw_val(price_mod, "exchange") or chart_meta.get("exchangeName"),
        "fullExchangeName": _raw_val(price_mod, "exchangeName") or chart_meta.get("fullExchangeName"),
        "currency": _raw_val(price_mod, "currency") or chart_meta.get("currency"),
        "financialCurrency": _raw_val(fd_mod, "financialCurrency") or _raw_val(price_mod, "currency") or chart_meta.get("currency"),
        "sector": ap_mod.get("sector"),
        "industry": ap_mod.get("industry"),
        "longBusinessSummary": ap_mod.get("longBusinessSummary"),
        "currentPrice": _safe_float(_raw_val(fd_mod, "currentPrice")) or _safe_float(_raw_val(price_mod, "regularMarketPrice")) or _safe_float(chart_meta.get("regularMarketPrice")),
        "regularMarketPrice": _safe_float(_raw_val(price_mod, "regularMarketPrice")) or _safe_float(chart_meta.get("regularMarketPrice")),
        "previousClose": _safe_float(_raw_val(sd_mod, "previousClose")) or _safe_float(_raw_val(price_mod, "regularMarketPreviousClose")) or _safe_float(chart_meta.get("chartPreviousClose")),
        "marketCap": _safe_float(_raw_val(price_mod, "marketCap")) or _safe_float(_raw_val(sd_mod, "marketCap")),
        "trailingPE": _safe_float(_raw_val(sd_mod, "trailingPE")),
        "forwardPE": _safe_float(_raw_val(sd_mod, "forwardPE")) or _safe_float(_raw_val(ks_mod, "forwardPE")),
        "priceToBook": _safe_float(_raw_val(ks_mod, "priceToBook")),
        "pegRatio": _safe_float(_raw_val(ks_mod, "pegRatio")),
        "trailingPegRatio": _safe_float(_raw_val(ks_mod, "pegRatio")),
        "enterpriseToEbitda": _safe_float(_raw_val(ks_mod, "enterpriseToEbitda")),
        "returnOnEquity": _safe_float(_raw_val(fd_mod, "returnOnEquity")),
        "returnOnAssets": _safe_float(_raw_val(fd_mod, "returnOnAssets")),
        "operatingMargins": _safe_float(_raw_val(fd_mod, "operatingMargins")),
        "profitMargins": _safe_float(_raw_val(fd_mod, "profitMargins")) or _safe_float(_raw_val(ks_mod, "profitMargins")),
        "revenueGrowth": _safe_float(_raw_val(fd_mod, "revenueGrowth")),
        "earningsGrowth": _safe_float(_raw_val(fd_mod, "earningsGrowth")),
        "debtToEquity": _safe_float(_raw_val(fd_mod, "debtToEquity")),
        "currentRatio": _safe_float(_raw_val(fd_mod, "currentRatio")),
        "quickRatio": _safe_float(_raw_val(fd_mod, "quickRatio")),
        "dividendRate": _safe_float(_raw_val(sd_mod, "dividendRate")),
        "dividendYield": _safe_float(_raw_val(sd_mod, "dividendYield")),
        "payoutRatio": _safe_float(_raw_val(sd_mod, "payoutRatio")),
        "trailingEps": _safe_float(_raw_val(ks_mod, "trailingEps")),
        "forwardEps": _safe_float(_raw_val(ks_mod, "forwardEps")),
        "bookValue": _safe_float(_raw_val(ks_mod, "bookValue")),
        "sharesOutstanding": _safe_float(_raw_val(ks_mod, "sharesOutstanding")),
        "freeCashflow": _safe_float(_raw_val(fd_mod, "freeCashflow")),
        "operatingCashflow": _safe_float(_raw_val(fd_mod, "operatingCashflow")),
        "totalCash": _safe_float(_raw_val(fd_mod, "totalCash")),
        "totalDebt": _safe_float(_raw_val(fd_mod, "totalDebt")),
        "totalRevenue": _safe_float(_raw_val(fd_mod, "totalRevenue")),
        "targetMeanPrice": _safe_float(_raw_val(fd_mod, "targetMeanPrice")),
        "targetLowPrice": _safe_float(_raw_val(fd_mod, "targetLowPrice")),
        "targetHighPrice": _safe_float(_raw_val(fd_mod, "targetHighPrice")),
        "recommendationKey": _raw_val(fd_mod, "recommendationKey"),
        "recommendationMean": _safe_float(_raw_val(fd_mod, "recommendationMean")),
        "numberOfAnalystOpinions": _raw_val(fd_mod, "numberOfAnalystOpinions"),
        "fiftyTwoWeekHigh": _safe_float(_raw_val(sd_mod, "fiftyTwoWeekHigh")) or _safe_float(chart_meta.get("fiftyTwoWeekHigh")),
        "fiftyTwoWeekLow": _safe_float(_raw_val(sd_mod, "fiftyTwoWeekLow")) or _safe_float(chart_meta.get("fiftyTwoWeekLow")),
        "fiftyDayAverage": _safe_float(_raw_val(sd_mod, "fiftyDayAverage")),
        "twoHundredDayAverage": _safe_float(_raw_val(sd_mod, "twoHundredDayAverage")),
    }

    # Parse 4-year monthly close/volume series
    monthly_series: List[Dict[str, Any]] = []
    mo_timestamps = chart_4y.get("timestamp") or []
    mo_quote = ((chart_4y.get("indicators") or {}).get("quote") or [{}])[0]
    mo_adj = ((chart_4y.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose") or []
    mo_closes = mo_adj if len(mo_adj) == len(mo_timestamps) else (mo_quote.get("close") or [])
    mo_vols = mo_quote.get("volume") or []
    for idx, ts in enumerate(mo_timestamps):
        c = _safe_float(mo_closes[idx]) if idx < len(mo_closes) else None
        if c is None and idx < len(mo_quote.get("close") or []):
            c = _safe_float(mo_quote["close"][idx])
        if c is None or c <= 0:
            continue
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        vol = _safe_float(mo_vols[idx]) if idx < len(mo_vols) else None
        monthly_series.append(
            {
                "date": dt.strftime("%Y-%m-%d"),
                "year": dt.year,
                "month": dt.month,
                "close": round(c, 4),
                "volume": vol,
            }
        )

    # Parse 1-year daily OHLCV for technicals, latest OHLC (四本値), & 1y return
    daily_closes: List[float] = []
    d_quote = ((chart_1y.get("indicators") or {}).get("quote") or [{}])[0]
    d_ts = chart_1y.get("timestamp") or []
    d_opens = d_quote.get("open") or []
    d_highs = d_quote.get("high") or []
    d_lows = d_quote.get("low") or []
    d_vols = d_quote.get("volume") or []
    latest_ohlc: Dict[str, Any] = {}
    for idx, raw_c in enumerate(d_quote.get("close") or []):
        c = _safe_float(raw_c)
        if c is not None and c > 0:
            daily_closes.append(c)
            dt_str = datetime.fromtimestamp(d_ts[idx], tz=timezone.utc).strftime("%Y-%m-%d") if idx < len(d_ts) else ""
            latest_ohlc = {
                "date": dt_str,
                "open": round(_safe_float(d_opens[idx]), 4) if idx < len(d_opens) and _safe_float(d_opens[idx]) is not None else None,
                "high": round(_safe_float(d_highs[idx]), 4) if idx < len(d_highs) and _safe_float(d_highs[idx]) is not None else None,
                "low": round(_safe_float(d_lows[idx]), 4) if idx < len(d_lows) and _safe_float(d_lows[idx]) is not None else None,
                "close": round(c, 4),
                "volume": int(_safe_float(d_vols[idx])) if idx < len(d_vols) and _safe_float(d_vols[idx]) is not None else None,
            }

    current_price = info.get("currentPrice") or info.get("regularMarketPrice")
    if current_price is None and daily_closes:
        current_price = daily_closes[-1]
    if current_price is None and monthly_series:
        current_price = monthly_series[-1]["close"]

    if current_price is None:
        raise ValueError(f"銘柄「{symbol}」の株価データを取得できませんでした。銘柄コードをご確認ください。")

    previous_close = info.get("previousClose")
    if previous_close is None and len(daily_closes) >= 2:
        previous_close = daily_closes[-2]

    return_1y_pct = (
        round(((current_price / daily_closes[0]) - 1.0) * 100.0, 1)
        if daily_closes and daily_closes[0] > 0
        else None
    )

    # Technical indicators from 1y daily closes
    tech: Dict[str, Optional[float]] = {
        "sma_50": info.get("fiftyDayAverage"),
        "sma_200": info.get("twoHundredDayAverage"),
        "high_52w": info.get("fiftyTwoWeekHigh"),
        "low_52w": info.get("fiftyTwoWeekLow"),
        "rsi_14": None,
        "volatility_annual_pct": None,
        "return_1y_pct": return_1y_pct,
    }
    if len(daily_closes) >= 20:
        arr = np.array(daily_closes, dtype=float)
        if len(arr) >= 50 and tech["sma_50"] is None:
            tech["sma_50"] = round(float(np.mean(arr[-50:])), 4)
        if len(arr) >= 200 and tech["sma_200"] is None:
            tech["sma_200"] = round(float(np.mean(arr[-200:])), 4)
        tech["high_52w"] = tech["high_52w"] or round(float(np.max(arr)), 4)
        tech["low_52w"] = tech["low_52w"] or round(float(np.min(arr)), 4)
        deltas = np.diff(arr)
        if len(deltas) >= 14:
            recent = deltas[-14:]
            gain = float(np.mean(np.clip(recent, 0, None)))
            loss = float(np.mean(np.clip(-recent, 0, None)))
            tech["rsi_14"] = 100.0 if loss == 0 else round(100.0 - (100.0 / (1.0 + gain / loss)), 1)
        rets = deltas / arr[:-1]
        if len(rets) >= 20:
            tech["volatility_annual_pct"] = round(float(np.std(rets) * math.sqrt(252) * 100.0), 1)

    # Annual trends & full PL/BS/CF statements from fundamentals-timeseries
    rev_rows = ts_map.get("annualTotalRevenue") or ts_map.get("annualOperatingRevenue") or {}
    op_rows = ts_map.get("annualOperatingIncome") or ts_map.get("annualEBIT") or {}
    net_rows = ts_map.get("annualNetIncome") or {}
    fcf_rows = ts_map.get("annualFreeCashFlow") or {}
    ocf_rows = ts_map.get("annualOperatingCashFlow") or {}
    int_rows = ts_map.get("annualInterestExpense") or {}
    equity_rows = ts_map.get("annualStockholdersEquity") or ts_map.get("annualCommonStockEquity") or {}
    assets_rows = ts_map.get("annualTotalAssets") or {}
    debt_rows = ts_map.get("annualTotalDebt") or {}
    cash_rows = ts_map.get("annualCashAndCashEquivalents") or {}

    all_years = sorted(
        set(rev_rows.keys())
        | set(op_rows.keys())
        | set(net_rows.keys())
        | set(fcf_rows.keys())
        | set(assets_rows.keys())
        | set(equity_rows.keys())
    )
    annual_trends: List[AnnualTrendPoint] = []
    for yr in all_years[-5:]:
        rev = rev_rows.get(yr)
        op = op_rows.get(yr)
        net = net_rows.get(yr)
        fcf = fcf_rows.get(yr)
        ocf = ocf_rows.get(yr)
        op_margin = round((op / rev) * 100.0, 2) if (rev and op is not None and rev > 0) else None
        annual_trends.append(
            AnnualTrendPoint(
                year=yr,
                revenue=rev,
                operating_income=op,
                net_income=net,
                operating_margin_pct=op_margin,
                operating_cash_flow=ocf,
                free_cash_flow=fcf,
                total_assets=assets_rows.get(yr),
                stockholders_equity=equity_rows.get(yr),
                total_debt=debt_rows.get(yr),
                cash_equivalents=cash_rows.get(yr),
            )
        )

    derived: Dict[str, Optional[float]] = {}
    if equity_rows and assets_rows:
        latest_eq_yr = max(equity_rows.keys())
        eq_val = equity_rows.get(latest_eq_yr)
        as_val = assets_rows.get(latest_eq_yr) or assets_rows[max(assets_rows.keys())]
        if eq_val is not None and as_val and as_val > 0:
            derived["equity_ratio_pct"] = round((eq_val / as_val) * 100.0, 2)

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

    rev_sorted = sorted(rev_rows.items())
    if len(rev_sorted) >= 2:
        y0_val = rev_sorted[0][1]
        yn_val = rev_sorted[-1][1]
        span = max(1, len(rev_sorted) - 1)
        if y0_val > 0 and yn_val > 0:
            derived["revenue_cagr_pct"] = round(((yn_val / y0_val) ** (1.0 / span) - 1.0) * 100.0, 2)

    rev_growth_streak = 0
    for i in range(len(rev_sorted) - 1, 0, -1):
        if rev_sorted[i][1] > rev_sorted[i - 1][1]:
            rev_growth_streak += 1
        else:
            break
    derived["rev_growth_streak"] = float(rev_growth_streak)

    return {
        "symbol": symbol,
        "info": info,
        "current_price": current_price,
        "previous_close": previous_close,
        "latest_ohlc": latest_ohlc,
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
        parsed = email.utils.parsedate_to_datetime(s)
        return parsed.strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    try:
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
    items: List[NewsDisclosureItem] = []
    try:
        async with httpx.AsyncClient(timeout=5.0, headers=BROWSER_HEADERS, follow_redirects=True) as client:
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
                if " - " in title and title.endswith(source):
                    title = title[: -(len(source) + 3)].strip()
                if title:
                    items.append(classify_news_item(title, source, pub, link))
    except Exception:
        return items
    return items


async def _fetch_jquants_enrichment(symbol: str, ds_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Optional J-Quants API V2 enrichment for Japanese equities (x-api-key auth)."""
    api_key = (ds_cfg.get("jquants_api_key") or ds_cfg.get("jquants_refresh_token") or "").strip()
    if not api_key:
        return {}

    code = symbol.split(".")[0].upper()
    if not code:
        return {}

    result: Dict[str, Any] = {}
    headers = {"x-api-key": api_key}
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=headers) as client:
            r_fins = await client.get(
                "https://api.jquants.com/v2/fins/summary",
                params={"code": code},
            )
            if r_fins.status_code == 200:
                payload = r_fins.json()
                stmts = payload.get("data") or payload.get("statements") or []
                if stmts:
                    latest = stmts[-1]
                    result["source_used"] = "J-Quants API V2 (東証公式決算短信)"
                    result["latest_statement"] = latest
                    disc_date = latest.get("DiscDate") or latest.get("DisclosedDate") or ""
                    doc_type = latest.get("DocType") or latest.get("TypeOfDocument") or "決算短信"
                    fc_op = latest.get("FOP") or latest.get("ForecastOperatingProfit") or ""
                    sales = latest.get("Sales") or latest.get("NetSales") or ""
                    op = latest.get("OP") or latest.get("OperatingProfit") or ""
                    parts = [f"【東証公式開示】{doc_type}（{disc_date}）"]
                    if sales:
                        try:
                            parts.append(f"売上 {float(sales) / 1e8:,.0f}億円")
                        except Exception:
                            pass
                    if op:
                        try:
                            parts.append(f"営業利益 {float(op) / 1e8:,.0f}億円")
                        except Exception:
                            pass
                    if fc_op:
                        try:
                            parts.append(f"通期予想営業利益 {float(fc_op) / 1e8:,.0f}億円")
                        except Exception:
                            pass
                    result["disclosures"] = [
                        classify_news_item(
                            title=" / ".join(parts),
                            source="J-Quants V2 (東証公式)",
                            published_at=disc_date or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                            url="https://jpx-jquants.com/",
                            default_category="disclosure",
                        )
                    ]
    except Exception as exc:
        logger.warning("J-Quants V2 fetch error for %s: %s", symbol, exc)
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
                api_key = (ds_cfg.get("jquants_api_key") or ds_cfg.get("jquants_refresh_token") or "").strip()
                if not api_key:
                    return {"ok": False, "message": "J-Quants APIキー（V2）が未設定です"}
                r = await client.get(
                    "https://api.jquants.com/v2/equities/master",
                    params={"code": "7203"},
                    headers={"x-api-key": api_key},
                )
                if r.status_code == 200:
                    data = r.json().get("data") or []
                    sample_name = data[0].get("CoName") if data and isinstance(data[0], dict) else ""
                    suffix = f"（取得テスト: {sample_name}）" if sample_name else ""
                    return {"ok": True, "message": f"J-Quants API V2 接続成功{suffix}"}
                if r.status_code in (401, 403):
                    return {"ok": False, "message": f"J-Quants API V2 認証エラー (HTTP {r.status_code}) — ダッシュボード発行のAPIキーをご確認ください"}
                return {"ok": False, "message": f"J-Quants API V2 接続失敗 (HTTP {r.status_code})"}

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

            if provider == "gemini":
                key = (ds_cfg.get("gemini_api_key") or "").strip()
                if not key:
                    return {"ok": False, "message": "Gemini APIキーが未設定です"}
                r = await client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    params={"key": key},
                )
                if r.status_code == 200 and isinstance(r.json().get("models"), list):
                    return {"ok": True, "message": "Gemini API 接続成功（AI分析機能が利用可能になります）"}
                return {"ok": False, "message": f"Gemini API接続失敗 (HTTP {r.status_code}) — APIキーをご確認ください"}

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
        for k in ("jquants_api_key", "jquants_refresh_token", "jquants_email", "edinet_api_key", "finnhub_api_key", "alpha_vantage_api_key")
    )
    cache_key = sym if not has_custom_api else f"{sym}::custom"
    now = time.time()
    if not force_refresh and not has_custom_api and cache_key in _CACHE:
        ts, cached = _CACHE[cache_key]
        if now - ts < _CACHE_TTL_SEC:
            return cached

    # 1. Core pure-httpx Yahoo Finance fetch
    core = await _fetch_yahoo_core_async(sym)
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

    dedup_news: List[NewsDisclosureItem] = []
    seen_titles: set[str] = set()
    for item in news_items:
        key = item.title.strip().lower()[:48]
        if key in seen_titles:
            continue
        seen_titles.add(key)
        dedup_news.append(item)

    top_news = dedup_news[:18]
    if top_news:
        try:
            ja_titles = await translate_titles_to_ja([n.title for n in top_news])
            for n, ja_t in zip(top_news, ja_titles):
                if ja_t:
                    n.title = ja_t
        except Exception:
            pass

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
        "latest_ohlc": core.get("latest_ohlc") or {},
        "info": info,
        "derived": core["derived"],
        "technical": core["technical"],
        "annual_trends": core["annual_trends"],
        "monthly_series": core["monthly_series"],
        "news_disclosures": [n.model_dump() for n in top_news],
        "data_sources_used": data_sources_used,
        "extra_meta": extra_meta,
    }
    if not has_custom_api:
        _CACHE[cache_key] = (now, bundle)
    return bundle
