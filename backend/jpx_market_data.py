"""Official JPX free public data & market overview module with respectful 3h-6h server-side caching.

Provides zero-cost, official JPX & market data without hammering upstream servers:
- Earnings announcement schedule (決算発表予定日: JPX official kessan*.xlsx)
- Institutional short-selling position reports (空売り残高報告: JPX official *_Short_Positions.xls)
- Weekly investor-type trading summary (投資部門別売買状況: JPX official stock_1_w_*.xlsx)
- Market-wide weekly margin balance summary (信用取引現在高: JPX official *_mtcurrent.xlsx)
- TSE trading calendar (取引カレンダー: Japanese market holidays & next trading day)
- Major market index OHLC (指数四本値: Nikkei 225, TOPIX ETF, S&P 500, NASDAQ, Hang Seng)
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
import xlrd

logger = logging.getLogger("kabu-tsushinbo.jpx")

JST = timezone(timedelta(hours=9))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
}

# Respectful server-side TTLs (3h = max 8 refreshes/day; 6h = max 4 refreshes/day)
TTL_3H = 10800
TTL_6H = 21600

_LOCKS: Dict[str, asyncio.Lock] = {}
_CACHE: Dict[str, Tuple[float, Any]] = {}


def _get_lock(key: str) -> asyncio.Lock:
    if key not in _LOCKS:
        _LOCKS[key] = asyncio.Lock()
    return _LOCKS[key]


def _excel_serial_to_iso(val: Any) -> str:
    try:
        num = float(str(val).strip())
        if num < 30000 or num > 65000:
            return str(val).strip()
        dt = date(1899, 12, 30) + timedelta(days=int(round(num)))
        return dt.isoformat()
    except Exception:
        return str(val or "").strip()


def _parse_xlsx_rows(content: bytes) -> List[Dict[int, str]]:
    """Parse first worksheet of an .xlsx file into a list of {col_idx: str} dicts using stdlib."""
    zf = zipfile.ZipFile(io.BytesIO(content))
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    shared: List[str] = []
    if "xl/sharedStrings.xml" in zf.namelist():
        ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
        shared = ["".join(t.text or "" for t in si.findall(".//m:t", ns)) for si in ss_root.findall("m:si", ns)]

    sheets = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
    if not sheets:
        return []
    ws_root = ET.fromstring(zf.read(sheets[0]))

    def col_idx(cell_ref: str) -> int:
        letters = "".join(ch for ch in cell_ref if ch.isalpha())
        idx = 0
        for ch in letters:
            idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
        return idx - 1

    rows: List[Dict[int, str]] = []
    for row in ws_root.findall(".//m:sheetData/m:row", ns):
        cols: Dict[int, str] = {}
        for c in row.findall("m:c", ns):
            ci = col_idx(c.attrib.get("r", "A1"))
            t = c.attrib.get("t")
            v = c.find("m:v", ns)
            if v is None:
                is_el = c.find("m:is", ns)
                val = "".join(x.text or "" for x in is_el.findall(".//m:t", ns)) if is_el is not None else ""
            elif t == "s":
                val = shared[int(v.text or "0")]
            else:
                val = v.text or ""
            cols[ci] = val.strip()
        rows.append(cols)
    return rows


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except Exception:
        return None


# ---------------- 1. TSE Trading Calendar (取引カレンダー) ----------------

# Fixed & computed Japanese national holidays + TSE year-end/new-year closures (2025-2028)
_JP_HOLIDAYS: Dict[str, str] = {
    # 2026
    "2026-01-01": "元日（東証休場）",
    "2026-01-02": "年始休業（東証休場）",
    "2026-01-03": "年始休業（東証休場）",
    "2026-01-12": "成人の日",
    "2026-02-11": "建国記念の日",
    "2026-02-23": "天皇誕生日",
    "2026-03-20": "春分の日",
    "2026-04-29": "昭和の日",
    "2026-05-03": "憲法記念日",
    "2026-05-04": "みどりの日",
    "2026-05-05": "こどもの日",
    "2026-05-06": "振替休日",
    "2026-07-20": "海の日",
    "2026-08-11": "山の日",
    "2026-09-21": "敬老の日",
    "2026-09-22": "国民の休日",
    "2026-09-23": "秋分の日",
    "2026-10-12": "スポーツの日",
    "2026-11-03": "文化の日",
    "2026-11-23": "勤労感謝の日",
    "2026-12-31": "大晦日（東証休場）",
    # 2027
    "2027-01-01": "元日（東証休場）",
    "2027-01-02": "年始休業（東証休場）",
    "2027-01-03": "年始休業（東証休場）",
    "2027-01-11": "成人の日",
    "2027-02-11": "建国記念の日",
    "2027-02-23": "天皇誕生日",
    "2027-03-21": "春分の日",
    "2027-03-22": "振替休日",
    "2027-04-29": "昭和の日",
    "2027-05-03": "憲法記念日",
    "2027-05-04": "みどりの日",
    "2027-05-05": "こどもの日",
    "2027-07-19": "海の日",
    "2027-08-11": "山の日",
    "2027-09-20": "敬老の日",
    "2027-09-23": "秋分の日",
    "2027-10-11": "スポーツの日",
    "2027-11-03": "文化の日",
    "2027-11-23": "勤労感謝の日",
    "2027-12-31": "大晦日（東証休場）",
}


def get_tse_trading_calendar() -> Dict[str, Any]:
    """Compute today's TSE open/closed status, next trading day, and upcoming holidays."""
    now_jst = datetime.now(JST)
    today = now_jst.date()

    def is_holiday(d: date) -> Optional[str]:
        iso = d.isoformat()
        if iso in _JP_HOLIDAYS:
            return _JP_HOLIDAYS[iso]
        if d.weekday() == 5:
            return "土曜日（休場）"
        if d.weekday() == 6:
            return "日曜日（休場）"
        return None

    today_reason = is_holiday(today)
    is_trading_day = today_reason is None
    session_status = "休場日"
    if is_trading_day:
        hm = now_jst.hour * 100 + now_jst.minute
        if 900 <= hm < 1130:
            session_status = "前場取引中（9:00〜11:30）"
        elif 1130 <= hm < 1230:
            session_status = "昼休み（後場 12:30〜）"
        elif 1230 <= hm < 1530:
            session_status = "後場取引中（12:30〜15:30）"
        elif hm < 900:
            session_status = "寄り付き前（9:00開始）"
        else:
            session_status = "大引け後（取引終了）"

    next_td = today + timedelta(days=1)
    while is_holiday(next_td) is not None:
        next_td += timedelta(days=1)

    upcoming_holidays = []
    for iso_str in sorted(_JP_HOLIDAYS.keys()):
        if iso_str >= today.isoformat():
            upcoming_holidays.append({"date": iso_str, "name": _JP_HOLIDAYS[iso_str]})
            if len(upcoming_holidays) >= 5:
                break

    return {
        "today_jst": today.isoformat(),
        "now_jst": now_jst.strftime("%Y-%m-%d %H:%M JST"),
        "is_trading_day": is_trading_day,
        "today_reason": today_reason or "通常取引日",
        "session_status": session_status,
        "next_trading_day": next_td.isoformat(),
        "upcoming_holidays": upcoming_holidays,
    }


# ---------------- 2. Earnings Announcement Schedule (決算発表予定日) ----------------


async def get_jpx_earnings_schedule() -> Dict[str, Any]:
    """Fetch and cache JPX official earnings announcement schedule Excel files (6h TTL)."""
    key = "jpx_earnings_schedule"
    now = time.time()
    if key in _CACHE and now - _CACHE[key][0] < TTL_6H:
        return _CACHE[key][1]

    async with _get_lock(key):
        now = time.time()
        if key in _CACHE and now - _CACHE[key][0] < TTL_6H:
            return _CACHE[key][1]

        by_code: Dict[str, Dict[str, str]] = {}
        upcoming_list: List[Dict[str, str]] = []
        as_of_dates: List[str] = []

        try:
            async with httpx.AsyncClient(timeout=15.0, headers=HEADERS, follow_redirects=True) as client:
                page = await client.get("https://www.jpx.co.jp/listing/event-schedules/financial-announcement/index.html")
                if page.status_code == 200:
                    hrefs = re.findall(r'href="([^"]+\.xlsx)"', page.text, re.I)
                    for href in hrefs[:3]:
                        url = href if href.startswith("http") else f"https://www.jpx.co.jp{href}"
                        r = await client.get(url)
                        if r.status_code != 200:
                            continue
                        rows = _parse_xlsx_rows(r.content)
                        for cols in rows:
                            c0 = cols.get(0, "")
                            if "現在" in c0 and "202" in c0:
                                as_of_dates.append(c0)
                            code = unicodedata.normalize("NFKC", cols.get(1, "")).strip().upper()
                            if not re.match(r"^[0-9A-Z]{4}$", code):
                                continue
                            sched_date = _excel_serial_to_iso(cols.get(0, ""))
                            if not re.match(r"^\d{4}-\d{2}-\d{2}$", sched_date):
                                continue
                            rec = {
                                "code": code,
                                "symbol": f"{code}.T",
                                "date": sched_date,
                                "name": unicodedata.normalize("NFKC", cols.get(2, "")).strip(),
                                "fiscal_end": _excel_serial_to_iso(cols.get(4, "")),
                                "sector": cols.get(5, ""),
                                "quarter_type": unicodedata.normalize("NFKC", cols.get(7, "")).strip(),
                                "market_segment": cols.get(9, ""),
                            }
                            by_code[code] = rec
                            upcoming_list.append(rec)
        except Exception as exc:
            logger.warning("JPX earnings schedule fetch error: %s", exc)

        today_iso = datetime.now(JST).date().isoformat()
        upcoming_list.sort(key=lambda x: (x["date"], x["code"]))
        future_only = [x for x in upcoming_list if x["date"] >= today_iso]
        result = {
            "as_of": as_of_dates[-1] if as_of_dates else today_iso,
            "total_scheduled": len(by_code),
            "by_code": by_code,
            "upcoming": (future_only or upcoming_list[-30:])[:30],
            "cached_at": datetime.now(JST).strftime("%Y-%m-%d %H:%M JST"),
        }
        _CACHE[key] = (time.time(), result)
        return result


# ---------------- 3. Short-Selling Positions (空売り残高報告) ----------------


async def get_jpx_short_positions() -> Dict[str, Any]:
    """Fetch and cache latest JPX institutional short-selling position report .xls (3h TTL)."""
    key = "jpx_short_positions"
    now = time.time()
    if key in _CACHE and now - _CACHE[key][0] < TTL_3H:
        return _CACHE[key][1]

    async with _get_lock(key):
        now = time.time()
        if key in _CACHE and now - _CACHE[key][0] < TTL_3H:
            return _CACHE[key][1]

        by_code: Dict[str, List[Dict[str, Any]]] = {}
        disclosed_date = ""
        file_name = ""

        try:
            async with httpx.AsyncClient(timeout=15.0, headers=HEADERS, follow_redirects=True) as client:
                page = await client.get("https://www.jpx.co.jp/markets/public/short-selling/index.html")
                if page.status_code == 200:
                    hrefs = re.findall(r'href="([^"]+Short_Positions\.xls)"', page.text, re.I)
                    if hrefs:
                        href = hrefs[0]
                        file_name = href.split("/")[-1]
                        url = href if href.startswith("http") else f"https://www.jpx.co.jp{href}"
                        r = await client.get(url)
                        if r.status_code == 200:
                            wb = xlrd.open_workbook(file_contents=r.content)
                            sh = wb.sheet_by_index(0)
                            for ri in range(sh.nrows):
                                c1 = str(sh.cell_value(ri, 1)).strip() if sh.ncols > 1 else ""
                                c2 = str(sh.cell_value(ri, 2)).strip() if sh.ncols > 2 else ""
                                if "公表年月日" in c1 and sh.ncols > 2:
                                    disclosed_date = _excel_serial_to_iso(sh.cell_value(ri, 2))
                                    continue
                                # Normalize numeric code like "7203.0" -> "7203"
                                code = re.sub(r"\.0$", "", unicodedata.normalize("NFKC", c2)).strip().upper()
                                if not re.match(r"^[0-9A-Z]{4}$", code):
                                    continue
                                calc_date = _excel_serial_to_iso(sh.cell_value(ri, 1))
                                stock_name = unicodedata.normalize("NFKC", str(sh.cell_value(ri, 3))).split()[0]
                                seller = str(sh.cell_value(ri, 5)).strip() if sh.ncols > 5 else ""
                                ratio_raw = _to_float(sh.cell_value(ri, 10)) if sh.ncols > 10 else None
                                shares_raw = _to_float(sh.cell_value(ri, 11)) if sh.ncols > 11 else None
                                ratio_pct = round(ratio_raw * 100.0, 2) if ratio_raw is not None else None
                                by_code.setdefault(code, []).append(
                                    {
                                        "code": code,
                                        "symbol": f"{code}.T",
                                        "stock_name": stock_name,
                                        "calc_date": calc_date,
                                        "seller": seller,
                                        "ratio_pct": ratio_pct,
                                        "shares": int(shares_raw) if shares_raw is not None else None,
                                    }
                                )
        except Exception as exc:
            logger.warning("JPX short positions fetch error: %s", exc)

        # Build top-shorted stocks ranking by total reported institutional short ratio
        ranking: List[Dict[str, Any]] = []
        for code, entries in by_code.items():
            total_pct = round(sum(e["ratio_pct"] or 0.0 for e in entries), 2)
            ranking.append(
                {
                    "code": code,
                    "symbol": f"{code}.T",
                    "stock_name": entries[0]["stock_name"],
                    "institution_count": len(entries),
                    "total_short_pct": total_pct,
                    "top_seller": entries[0]["seller"],
                    "latest_date": max(e["calc_date"] for e in entries),
                }
            )
        ranking.sort(key=lambda x: (-x["total_short_pct"], -x["institution_count"]))

        result = {
            "disclosed_date": disclosed_date,
            "file_name": file_name,
            "total_reports": sum(len(v) for v in by_code.values()),
            "unique_stocks": len(by_code),
            "by_code": by_code,
            "top_shorted": ranking[:15],
            "cached_at": datetime.now(JST).strftime("%Y-%m-%d %H:%M JST"),
        }
        _CACHE[key] = (time.time(), result)
        return result


# ---------------- 4. Weekly Investor-Type Trading (投資部門別売買状況) ----------------


async def get_jpx_investor_type() -> Dict[str, Any]:
    """Fetch and cache latest JPX weekly investor-type trading summary .xlsx (6h TTL)."""
    key = "jpx_investor_type"
    now = time.time()
    if key in _CACHE and now - _CACHE[key][0] < TTL_6H:
        return _CACHE[key][1]

    async with _get_lock(key):
        now = time.time()
        if key in _CACHE and now - _CACHE[key][0] < TTL_6H:
            return _CACHE[key][1]

        summary: Dict[str, Any] = {"available": False, "sectors": []}
        try:
            async with httpx.AsyncClient(timeout=15.0, headers=HEADERS, follow_redirects=True) as client:
                page = await client.get("https://www.jpx.co.jp/markets/statistics-equities/investor-type/index.html")
                if page.status_code == 200:
                    hrefs = re.findall(r'href="([^"]+stock_1_w_[^"]+\.xlsx)"', page.text, re.I)
                    if hrefs:
                        href = hrefs[0]
                        url = href if href.startswith("http") else f"https://www.jpx.co.jp{href}"
                        r = await client.get(url)
                        if r.status_code == 200:
                            rows = _parse_xlsx_rows(r.content)
                            # Find "東証プライム" shares row and the immediately following "金額 Value" row (千円単位)
                            period_code = ""
                            val_row: Optional[Dict[int, str]] = None
                            for idx, cols in enumerate(rows):
                                if "東証プライム" in cols.get(1, ""):
                                    period_code = cols.get(0, "")
                                    if idx + 1 < len(rows) and "金額" in rows[idx + 1].get(2, ""):
                                        val_row = rows[idx + 1]
                                        break
                            if val_row:
                                # Column indices (0-based):
                                # F=5 自己現金差引, J=9 自己信用差引, N=13 個人現金差引, R=17 個人信用差引,
                                # V=21 海外法人差引, Z=25 海外個人差引, AH=33 投資信託差引, AL=37 事業法人差引
                                def oku(ci: int) -> Optional[float]:
                                    v = _to_float(val_row.get(ci))
                                    # Value is in 千円 (1000 JPY) -> divide by 100,000 for 億円
                                    return round(v / 100000.0, 1) if v is not None else None

                                foreign_corp = oku(21) or 0.0
                                foreign_ind = oku(25) or 0.0
                                foreign_net = round(foreign_corp + foreign_ind, 1)
                                ind_cash = oku(13) or 0.0
                                ind_margin = oku(17) or 0.0
                                ind_net = round(ind_cash + ind_margin, 1)
                                biz_corp = oku(37) or 0.0
                                inv_trust = oku(33) or 0.0
                                prop_net = round((oku(5) or 0.0) + (oku(9) or 0.0), 1)

                                m_dates = re.search(r"stock_1_w_(\d{8})_(\d{8})", href)
                                week_label = (
                                    f"{m_dates.group(1)[:4]}/{m_dates.group(1)[4:6]}/{m_dates.group(1)[6:]} 〜 "
                                    f"{m_dates.group(2)[4:6]}/{m_dates.group(2)[6:]}"
                                    if m_dates else period_code
                                )
                                summary = {
                                    "available": True,
                                    "market": "東証プライム市場",
                                    "week_label": week_label,
                                    "unit": "億円（差引：＋買い越し / −売り越し）",
                                    "sectors": [
                                        {"label": "海外投資家", "net_oku": foreign_net, "note": "日本株のトレンドを左右する最大勢力"},
                                        {"label": "個人投資家（現金＋信用）", "net_oku": ind_net, "note": f"現金 {ind_cash:+.1f}億 / 信用 {ind_margin:+.1f}億"},
                                        {"label": "事業法人（自社株買い等）", "net_oku": biz_corp, "note": "企業の自社株買い需要の目安"},
                                        {"label": "投資信託", "net_oku": inv_trust, "note": "NISA・ファンド経由の資金フロー"},
                                        {"label": "証券自己", "net_oku": prop_net, "note": "証券会社の自己勘定"},
                                    ],
                                    "cached_at": datetime.now(JST).strftime("%Y-%m-%d %H:%M JST"),
                                }
        except Exception as exc:
            logger.warning("JPX investor type fetch error: %s", exc)

        _CACHE[key] = (time.time(), summary)
        return summary


# ---------------- 5. Market-Wide Margin Balance (東証信用取引現在高) ----------------


async def get_jpx_margin_summary() -> Dict[str, Any]:
    """Fetch and cache latest JPX market-wide weekly margin balance .xlsx (6h TTL)."""
    key = "jpx_margin_summary"
    now = time.time()
    if key in _CACHE and now - _CACHE[key][0] < TTL_6H:
        return _CACHE[key][1]

    async with _get_lock(key):
        now = time.time()
        if key in _CACHE and now - _CACHE[key][0] < TTL_6H:
            return _CACHE[key][1]

        summary: Dict[str, Any] = {"available": False}
        try:
            async with httpx.AsyncClient(timeout=15.0, headers=HEADERS, follow_redirects=True) as client:
                page = await client.get("https://www.jpx.co.jp/markets/statistics-equities/margin/04.html")
                if page.status_code == 200:
                    hrefs = re.findall(r'href="([^"]+_mtcurrent\.xlsx)"', page.text, re.I)
                    if hrefs:
                        href = hrefs[0]
                        url = href if href.startswith("http") else f"https://www.jpx.co.jp{href}"
                        r = await client.get(url)
                        if r.status_code == 200:
                            rows = _parse_xlsx_rows(r.content)
                            # Find the grand total ("合計" + "金額") row in Two-Market / Tokyo columns
                            m_d = re.search(r"(\d{8})_mtcurrent", href)
                            as_of = f"{m_d.group(1)[:4]}-{m_d.group(1)[4:6]}-{m_d.group(1)[6:]}" if m_d else ""
                            for idx, cols in enumerate(rows):
                                if "信用取引残高合計" in cols.get(1, "") and idx + 1 < len(rows):
                                    val_row = rows[idx + 1]
                                    if "金額" not in val_row.get(3, ""):
                                        continue
                                    # Cols 4: sell, 5: sell chg, 6: buy, 7: buy chg (二市場, 単位: 百万円 -> ÷100 で 億円)
                                    sell_m = _to_float(val_row.get(4))
                                    sell_chg_m = _to_float(val_row.get(5))
                                    buy_m = _to_float(val_row.get(6))
                                    buy_chg_m = _to_float(val_row.get(7))
                                    if sell_m and buy_m and sell_m > 0:
                                        summary = {
                                            "available": True,
                                            "as_of": as_of,
                                            "buy_balance_oku": round(buy_m / 100.0, 1),
                                            "buy_change_oku": round((buy_chg_m or 0.0) / 100.0, 1),
                                            "sell_balance_oku": round(sell_m / 100.0, 1),
                                            "sell_change_oku": round((sell_chg_m or 0.0) / 100.0, 1),
                                            "margin_ratio": round(buy_m / sell_m, 2),
                                            "cached_at": datetime.now(JST).strftime("%Y-%m-%d %H:%M JST"),
                                        }
                                        break
        except Exception as exc:
            logger.warning("JPX margin summary fetch error: %s", exc)

        _CACHE[key] = (time.time(), summary)
        return summary


# ---------------- 6. Major Market Indices OHLC (主要指数四本値) ----------------

MAJOR_INDICES = [
    ("^N225", "日経平均株価 (Nikkei 225)", "JP", "¥"),
    ("1306.T", "TOPIX連動ETF (1306.T)", "JP", "¥"),
    ("^GSPC", "S&P 500", "US", ""),
    ("^IXIC", "NASDAQ 総合", "US", ""),
    ("^HSI", "香港ハンセン指数", "HK", ""),
    ("^STOXX50E", "ユーロ・ストックス50", "EU", ""),
]


async def get_major_indices_ohlc() -> List[Dict[str, Any]]:
    """Fetch major global market index OHLC and 1y return with 3-hour cache."""
    key = "major_indices_ohlc"
    now = time.time()
    if key in _CACHE and now - _CACHE[key][0] < TTL_3H:
        return _CACHE[key][1]

    async with _get_lock(key):
        now = time.time()
        if key in _CACHE and now - _CACHE[key][0] < TTL_3H:
            return _CACHE[key][1]

        async def _one(sym: str, label: str, region: str, prefix: str) -> Optional[Dict[str, Any]]:
            try:
                async with httpx.AsyncClient(timeout=8.0, headers=HEADERS) as client:
                    r = await client.get(
                        f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                        params={"range": "1y", "interval": "1d"},
                    )
                    if r.status_code != 200:
                        return None
                    res = (r.json().get("chart") or {}).get("result") or []
                    if not res:
                        return None
                    item = res[0]
                    meta = item.get("meta") or {}
                    q = ((item.get("indicators") or {}).get("quote") or [{}])[0]
                    closes = [c for c in (q.get("close") or []) if c is not None]
                    opens = [o for o in (q.get("open") or []) if o is not None]
                    highs = [h for h in (q.get("high") or []) if h is not None]
                    lows = [l for l in (q.get("low") or []) if l is not None]
                    if not closes:
                        return None
                    last_c = float(meta.get("regularMarketPrice") or closes[-1])
                    prev_c = float(closes[-2]) if len(closes) >= 2 else last_c
                    first_c = float(closes[0])
                    chg_pct = round(((last_c / prev_c) - 1.0) * 100.0, 2) if prev_c > 0 else 0.0
                    ret_1y_pct = round(((last_c / first_c) - 1.0) * 100.0, 1) if first_c > 0 else 0.0
                    return {
                        "symbol": sym,
                        "label": label,
                        "region": region,
                        "prefix": prefix,
                        "open": round(float(opens[-1]), 2) if opens else None,
                        "high": round(float(highs[-1]), 2) if highs else None,
                        "low": round(float(lows[-1]), 2) if lows else None,
                        "close": round(last_c, 2),
                        "change_pct": chg_pct,
                        "return_1y_pct": ret_1y_pct,
                    }
            except Exception:
                return None

        raw = await asyncio.gather(*[_one(*x) for x in MAJOR_INDICES])
        items = [x for x in raw if x is not None]
        _CACHE[key] = (time.time(), items)
        return items


async def get_stock_jpx_context(symbol: str, market: str) -> Dict[str, Any]:
    """Return cached JPX earnings schedule & institutional short positions for an individual stock."""
    if market != "JP":
        return {"earnings_schedule": None, "short_positions": [], "total_short_pct": 0.0}

    code = symbol.split(".")[0].upper()
    sched_data, short_data = await asyncio.gather(
        get_jpx_earnings_schedule(),
        get_jpx_short_positions(),
        return_exceptions=True,
    )

    earnings_info = None
    if isinstance(sched_data, dict):
        rec = (sched_data.get("by_code") or {}).get(code)
        if rec:
            today = datetime.now(JST).date()
            try:
                d_sched = date.fromisoformat(rec["date"])
                days_until = (d_sched - today).days
            except Exception:
                days_until = None
            earnings_info = {**rec, "days_until": days_until}

    short_list: List[Dict[str, Any]] = []
    if isinstance(short_data, dict):
        short_list = (short_data.get("by_code") or {}).get(code, [])

    total_short = round(sum(e.get("ratio_pct") or 0.0 for e in short_list), 2)
    return {
        "earnings_schedule": earnings_info,
        "short_positions": short_list[:10],
        "total_short_pct": total_short,
        "short_disclosed_date": short_data.get("disclosed_date", "") if isinstance(short_data, dict) else "",
    }


async def get_market_overview() -> Dict[str, Any]:
    """Return aggregated cached market dashboard (indices, TSE calendar, investor flows, margin, short-selling, earnings)."""
    indices, investor_type, margin_summary, short_pos, earnings = await asyncio.gather(
        get_major_indices_ohlc(),
        get_jpx_investor_type(),
        get_jpx_margin_summary(),
        get_jpx_short_positions(),
        get_jpx_earnings_schedule(),
    )
    return {
        "calendar": get_tse_trading_calendar(),
        "indices": indices,
        "investor_type": investor_type,
        "margin_summary": margin_summary,
        "short_positions_summary": {
            "disclosed_date": short_pos.get("disclosed_date", ""),
            "total_reports": short_pos.get("total_reports", 0),
            "unique_stocks": short_pos.get("unique_stocks", 0),
            "top_shorted": short_pos.get("top_shorted", []),
        },
        "earnings_schedule_summary": {
            "as_of": earnings.get("as_of", ""),
            "total_scheduled": earnings.get("total_scheduled", 0),
            "upcoming": earnings.get("upcoming", [])[:20],
        },
        "cache_policy": "サーバー側キャッシュ（3時間〜6時間TTL・1日最大4〜8回更新）",
    }
