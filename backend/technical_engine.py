"""Technical analysis engine: OHLCV multi-timeframe candles, trend & volatility indicators,
candlestick & chart pattern recognition, support/resistance/neckline detection, and Fibonacci anchors.
"""
from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

_TECH_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_TECH_CACHE_TTL_SEC = 1800  # 30 minutes per symbol

_YF_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}


def _round_opt(v: Optional[float], digits: int = 2) -> Optional[float]:
    if v is None or math.isnan(v) or math.isinf(v):
        return None
    return round(v, digits)


async def _fetch_yf_ohlcv(symbol: str, range_str: str, interval: str) -> List[Dict[str, Any]]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    params = {"range": range_str, "interval": interval, "includeAdjustedClose": "true"}
    async with httpx.AsyncClient(headers=_YF_HEADERS, timeout=18.0, follow_redirects=True) as client:
        resp = await client.get(url, params=params)
        if resp.status_code != 200:
            url2 = f"https://query2.finance.yahoo.com/v8/finance/chart/{symbol}"
            resp = await client.get(url2, params=params)
        if resp.status_code != 200:
            return []
        data = resp.json()
    results = (data.get("chart") or {}).get("result") or []
    if not results:
        return []
    r0 = results[0]
    ts_list = r0.get("timestamp") or []
    q = ((r0.get("indicators") or {}).get("quote") or [{}])[0]
    opens = q.get("open") or []
    highs = q.get("high") or []
    lows = q.get("low") or []
    closes = q.get("close") or []
    vols = q.get("volume") or []

    is_intraday = interval.endswith("m") or interval.endswith("h")
    candles: List[Dict[str, Any]] = []
    for i, ts in enumerate(ts_list):
        if i >= len(closes) or closes[i] is None:
            continue
        o = opens[i] if i < len(opens) and opens[i] is not None else closes[i]
        h = highs[i] if i < len(highs) and highs[i] is not None else max(o, closes[i])
        l = lows[i] if i < len(lows) and lows[i] is not None else min(o, closes[i])
        c = closes[i]
        v = vols[i] if i < len(vols) and vols[i] is not None else 0
        if any(x is None or math.isnan(float(x)) for x in (o, h, l, c)):
            continue
        dt_obj = datetime.fromtimestamp(int(ts), tz=timezone.utc)
        dt_str = dt_obj.strftime("%m/%d %H:%M") if is_intraday else dt_obj.strftime("%Y-%m-%d")
        candles.append({
            "date": dt_str,
            "open": round(float(o), 4),
            "high": round(float(h), 4),
            "low": round(float(l), 4),
            "close": round(float(c), 4),
            "volume": int(v or 0),
        })
    return candles


def _sma(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        if i >= period:
            acc -= values[i - period]
        if i >= period - 1:
            out.append(round(acc / period, 4))
        else:
            out.append(None)
    return out


def _ema(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    if not values:
        return out
    k = 2.0 / (period + 1.0)
    ema_val: Optional[float] = None
    for i, v in enumerate(values):
        if i < period - 1:
            out.append(None)
        elif i == period - 1:
            ema_val = sum(values[:period]) / period
            out.append(round(ema_val, 4))
        else:
            ema_val = v * k + (ema_val or v) * (1.0 - k)
            out.append(round(ema_val, 4))
    return out


def _bollinger(values: List[float], period: int = 20) -> Dict[str, List[Optional[float]]]:
    mid = _sma(values, period)
    u1: List[Optional[float]] = []
    l1: List[Optional[float]] = []
    u2: List[Optional[float]] = []
    l2: List[Optional[float]] = []
    bw: List[Optional[float]] = []
    for i in range(len(values)):
        m = mid[i]
        if m is None:
            u1.append(None); l1.append(None); u2.append(None); l2.append(None); bw.append(None)
            continue
        window = values[i - period + 1 : i + 1]
        var = sum((x - m) ** 2 for x in window) / period
        sd = math.sqrt(max(0.0, var))
        u1.append(round(m + sd, 4))
        l1.append(round(m - sd, 4))
        u2.append(round(m + 2.0 * sd, 4))
        l2.append(round(m - 2.0 * sd, 4))
        bw.append(round(((4.0 * sd) / m) * 100.0, 2) if m > 0 else None)
    return {"mid": mid, "u1": u1, "l1": l1, "u2": u2, "l2": l2, "bandwidth_pct": bw}


def _atr(candles: List[Dict[str, Any]], period: int = 14) -> List[Optional[float]]:
    trs: List[float] = []
    for i, c in enumerate(candles):
        h, l = c["high"], c["low"]
        if i == 0:
            trs.append(h - l)
        else:
            pc = candles[i - 1]["close"]
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return _sma(trs, period)


def _rsi(values: List[float], period: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    if len(values) <= period:
        return out
    gains: List[float] = []
    losses: List[float] = []
    for i in range(1, len(values)):
        diff = values[i] - values[i - 1]
        gains.append(max(0.0, diff))
        losses.append(max(0.0, -diff))
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    out[period] = 100.0 if avg_l == 0 else round(100.0 - (100.0 / (1.0 + avg_g / avg_l)), 1)
    for i in range(period, len(gains)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
        out[i + 1] = 100.0 if avg_l == 0 else round(100.0 - (100.0 / (1.0 + avg_g / avg_l)), 1)
    return out


def _macd(values: List[float]) -> Dict[str, List[Optional[float]]]:
    e12 = _ema(values, 12)
    e26 = _ema(values, 26)
    macd_line: List[Optional[float]] = []
    valid_vals: List[float] = []
    valid_idx: List[int] = []
    for i in range(len(values)):
        if e12[i] is not None and e26[i] is not None:
            v = round(e12[i] - e26[i], 4)
            macd_line.append(v)
            valid_vals.append(v)
            valid_idx.append(i)
        else:
            macd_line.append(None)
    sig_raw = _ema(valid_vals, 9)
    signal: List[Optional[float]] = [None] * len(values)
    hist: List[Optional[float]] = [None] * len(values)
    for j, idx in enumerate(valid_idx):
        if sig_raw[j] is not None:
            signal[idx] = sig_raw[j]
            hist[idx] = round((macd_line[idx] or 0.0) - sig_raw[j], 4)
    return {"macd": macd_line, "signal": signal, "hist": hist}


def _ichimoku(candles: List[Dict[str, Any]]) -> Dict[str, List[Optional[float]]]:
    n = len(candles)
    tenkan: List[Optional[float]] = [None] * n
    kijun: List[Optional[float]] = [None] * n
    span_a: List[Optional[float]] = [None] * n
    span_b: List[Optional[float]] = [None] * n
    for i in range(n):
        if i >= 8:
            w = candles[i - 8 : i + 1]
            tenkan[i] = round((max(x["high"] for x in w) + min(x["low"] for x in w)) / 2.0, 4)
        if i >= 25:
            w = candles[i - 25 : i + 1]
            kijun[i] = round((max(x["high"] for x in w) + min(x["low"] for x in w)) / 2.0, 4)
        if i >= 25 and tenkan[i] is not None and kijun[i] is not None:
            span_a[i] = round((tenkan[i] + kijun[i]) / 2.0, 4)
        if i >= 51:
            w = candles[i - 51 : i + 1]
            span_b[i] = round((max(x["high"] for x in w) + min(x["low"] for x in w)) / 2.0, 4)
    return {"tenkan": tenkan, "kijun": kijun, "span_a": span_a, "span_b": span_b}


def _wma(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    denom = period * (period + 1) / 2.0
    for i in range(len(values)):
        if i < period - 1:
            out.append(None)
        else:
            w = values[i - period + 1 : i + 1]
            acc = sum(val * (idx + 1) for idx, val in enumerate(w))
            out.append(round(acc / denom, 4))
    return out


def _obv(candles: List[Dict[str, Any]]) -> List[float]:
    out: List[float] = []
    acc = 0.0
    for i, c in enumerate(candles):
        v = float(c.get("volume") or 0)
        if i > 0:
            if c["close"] > candles[i - 1]["close"]:
                acc += v
            elif c["close"] < candles[i - 1]["close"]:
                acc -= v
        out.append(round(acc, 1))
    return out


def _stochastic(candles: List[Dict[str, Any]], k_period: int = 14, smooth_k: int = 3, d_period: int = 3) -> Dict[str, List[Optional[float]]]:
    n = len(candles)
    raw_k: List[Optional[float]] = [None] * n
    for i in range(k_period - 1, n):
        w = candles[i - k_period + 1 : i + 1]
        hh = max(x["high"] for x in w)
        ll = min(x["low"] for x in w)
        if hh > ll:
            raw_k[i] = round(((candles[i]["close"] - ll) / (hh - ll)) * 100.0, 1)
        else:
            raw_k[i] = 50.0
    # Smooth %K (Slow %K)
    slow_k: List[Optional[float]] = [None] * n
    for i in range(n):
        vals = [raw_k[j] for j in range(max(0, i - smooth_k + 1), i + 1) if raw_k[j] is not None]
        if len(vals) == smooth_k:
            slow_k[i] = round(sum(vals) / smooth_k, 1)
    # Slow %D
    slow_d: List[Optional[float]] = [None] * n
    for i in range(n):
        vals = [slow_k[j] for j in range(max(0, i - d_period + 1), i + 1) if slow_k[j] is not None]
        if len(vals) == d_period:
            slow_d[i] = round(sum(vals) / d_period, 1)
    return {"k": slow_k, "d": slow_d}


def _momentum(values: List[float], period: int = 10) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    for i in range(period, len(values)):
        out[i] = round(values[i] - values[i - period], 4)
    return out


def _cci(candles: List[Dict[str, Any]], period: int = 20) -> List[Optional[float]]:
    n = len(candles)
    tp = [(c["high"] + c["low"] + c["close"]) / 3.0 for c in candles]
    out: List[Optional[float]] = [None] * n
    for i in range(period - 1, n):
        w = tp[i - period + 1 : i + 1]
        ma = sum(w) / period
        md = sum(abs(x - ma) for x in w) / period
        out[i] = round((tp[i] - ma) / (0.015 * md), 1) if md > 1e-9 else 0.0
    return out


def _dmi(candles: List[Dict[str, Any]], period: int = 14) -> Dict[str, List[Optional[float]]]:
    n = len(candles)
    plus_di: List[Optional[float]] = [None] * n
    minus_di: List[Optional[float]] = [None] * n
    adx: List[Optional[float]] = [None] * n
    if n <= period + 1:
        return {"adx": adx, "plus_di": plus_di, "minus_di": minus_di}

    trs: List[float] = [0.0] * n
    pdm: List[float] = [0.0] * n
    mdm: List[float] = [0.0] * n
    for i in range(1, n):
        h, l, pc = candles[i]["high"], candles[i]["low"], candles[i - 1]["close"]
        trs[i] = max(h - l, abs(h - pc), abs(l - pc))
        up = h - candles[i - 1]["high"]
        dn = candles[i - 1]["low"] - l
        pdm[i] = up if (up > dn and up > 0) else 0.0
        mdm[i] = dn if (dn > up and dn > 0) else 0.0

    tr_s = sum(trs[1 : period + 1])
    p_s = sum(pdm[1 : period + 1])
    m_s = sum(mdm[1 : period + 1])
    dx_list: List[Optional[float]] = [None] * n

    for i in range(period, n):
        if i > period:
            tr_s = tr_s - (tr_s / period) + trs[i]
            p_s = p_s - (p_s / period) + pdm[i]
            m_s = m_s - (m_s / period) + mdm[i]
        pdi = (p_s / tr_s) * 100.0 if tr_s > 1e-9 else 0.0
        mdi = (m_s / tr_s) * 100.0 if tr_s > 1e-9 else 0.0
        plus_di[i] = round(pdi, 1)
        minus_di[i] = round(mdi, 1)
        denom = pdi + mdi
        dx_list[i] = (abs(pdi - mdi) / denom) * 100.0 if denom > 1e-9 else 0.0

    first_adx_idx = period * 2 - 1
    if first_adx_idx < n:
        valid_dx = [dx_list[j] for j in range(period, first_adx_idx + 1) if dx_list[j] is not None]
        if valid_dx:
            adx_val = sum(valid_dx) / len(valid_dx)
            adx[first_adx_idx] = round(adx_val, 1)
            for i in range(first_adx_idx + 1, n):
                if dx_list[i] is not None:
                    adx_val = (adx_val * (period - 1) + dx_list[i]) / period
                    adx[i] = round(adx_val, 1)
    return {"adx": adx, "plus_di": plus_di, "minus_di": minus_di}


def _williams_r(candles: List[Dict[str, Any]], period: int = 14) -> List[Optional[float]]:
    n = len(candles)
    out: List[Optional[float]] = [None] * n
    for i in range(period - 1, n):
        w = candles[i - period + 1 : i + 1]
        hh = max(x["high"] for x in w)
        ll = min(x["low"] for x in w)
        out[i] = round(((hh - candles[i]["close"]) / (hh - ll)) * -100.0, 1) if hh > ll else -50.0
    return out


def _volume_profile(candles: List[Dict[str, Any]], bins: int = 16) -> Dict[str, Any]:
    """Compute price-by-volume histogram and Point of Control (POC) for visible candles."""
    if not candles:
        return {"bins": [], "poc_price": None}
    lo = min(c["low"] for c in candles)
    hi = max(c["high"] for c in candles)
    if hi <= lo:
        return {"bins": [], "poc_price": round(lo, 2)}
    step = (hi - lo) / bins
    vols = [0.0] * bins
    for c in candles:
        tp = (c["high"] + c["low"] + c["close"]) / 3.0
        idx = min(bins - 1, max(0, int((tp - lo) / step)))
        vols[idx] += float(c.get("volume") or 0)
    max_v = max(vols) if vols else 0.0
    poc_idx = max(range(bins), key=lambda i: vols[i]) if max_v > 0 else bins // 2
    out_bins = []
    for i in range(bins):
        b_lo = lo + i * step
        b_hi = b_lo + step
        out_bins.append({
            "low": round(b_lo, 4),
            "high": round(b_hi, 4),
            "mid": round((b_lo + b_hi) / 2.0, 4),
            "volume": int(vols[i]),
            "pct": round((vols[i] / max_v) * 100.0, 1) if max_v > 0 else 0.0,
        })
    poc_price = round(lo + (poc_idx + 0.5) * step, 2)
    return {"bins": out_bins, "poc_price": poc_price}


def _detect_candlestick_patterns(candles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect classic Japanese candlestick patterns matching the reference sheets."""
    if len(candles) < 5:
        return []
    patterns: List[Dict[str, Any]] = []
    avg_range = sum(max(1e-6, c["high"] - c["low"]) for c in candles[-20:]) / min(20, len(candles))
    recent_start = max(2, len(candles) - 8)

    for i in range(recent_start, len(candles)):
        c = candles[i]
        p = candles[i - 1]
        p2 = candles[i - 2]
        rng = max(1e-6, c["high"] - c["low"])
        body = abs(c["close"] - c["open"])
        upper_wick = c["high"] - max(c["open"], c["close"])
        lower_wick = min(c["open"], c["close"]) - c["low"]
        is_bull = c["close"] >= c["open"]
        p_bull = p["close"] >= p["open"]
        p_body = abs(p["close"] - p["open"])
        trend_down = i >= 5 and candles[i - 1]["close"] < candles[i - 5]["close"]
        trend_up = i >= 5 and candles[i - 1]["close"] > candles[i - 5]["close"]

        # 1. 大陽線（丸坊主）/ 大陰線（丸坊主）
        if body >= avg_range * 1.15 and body / rng >= 0.78:
            if is_bull:
                patterns.append({"date": c["date"], "name": "大陽線（陽の丸坊主）", "bias": "bullish", "desc": "強い買い圧力を示す強気サイン"})
            else:
                patterns.append({"date": c["date"], "name": "大陰線（陰の丸坊主）", "bias": "bearish", "desc": "強い売り圧力を示す弱気サイン"})

        # 2. カラカサ（ハンマー / 首吊り線）
        elif lower_wick >= body * 2.0 and upper_wick <= body * 0.45 and rng >= avg_range * 0.6:
            if trend_down:
                patterns.append({"date": c["date"], "name": "カラカサ（ハンマー）", "bias": "bullish", "desc": "下落局面での下ヒゲ陽/陰線。底打ち反転の兆し"})
            elif trend_up:
                patterns.append({"date": c["date"], "name": "首吊り線（ハンギングマン）", "bias": "bearish", "desc": "高値圏での長い下ヒゲ。上昇一服・警戒サイン"})

        # 3. トンカチ（逆ハンマー / 流れ星）
        elif upper_wick >= body * 2.0 and lower_wick <= body * 0.45 and rng >= avg_range * 0.6:
            if trend_up:
                patterns.append({"date": c["date"], "name": "流れ星（上影線）", "bias": "bearish", "desc": "高値圏で長い上ヒゲ。上値の重さ・反転警戒"})
            elif trend_down:
                patterns.append({"date": c["date"], "name": "トンカチ（逆ハンマー）", "bias": "bullish", "desc": "安値圏で一時的に買いが入り、底打ち模索の兆し"})

        # 4. コマ / 十字線（寄付同時線）
        elif body / rng <= 0.12 and rng >= avg_range * 0.45:
            patterns.append({"date": c["date"], "name": "十字線（寄付同時線）", "bias": "neutral", "desc": "売り買い拮抗。相場の転換点・様子見を示唆"})

        # 5. 包み線（抱き線）
        if is_bull and not p_bull and c["open"] <= p["close"] and c["close"] >= p["open"] and body > p_body * 1.05:
            patterns.append({"date": c["date"], "name": "陽の包み線（抱き線）", "bias": "bullish", "desc": "前日の陰線を包み込む強い上昇転換サイン"})
        elif not is_bull and p_bull and c["open"] >= p["close"] and c["close"] <= p["open"] and body > p_body * 1.05:
            patterns.append({"date": c["date"], "name": "陰の包み線（抱き線）", "bias": "bearish", "desc": "前日の陽線を包み込む下落転換警戒サイン"})

        # 6. 毛抜き底 / 毛抜き天井
        tol = avg_range * 0.08
        if trend_down and not p_bull and is_bull and abs(c["low"] - p["low"]) <= tol:
            patterns.append({"date": c["date"], "name": "毛抜き底", "bias": "bullish", "desc": "2本連続で同水準の安値。下値堅く反転の兆し"})
        elif trend_up and p_bull and not is_bull and abs(c["high"] - p["high"]) <= tol:
            patterns.append({"date": c["date"], "name": "毛抜き天井", "bias": "bearish", "desc": "2本連続で同水準の高値。上値抵抗・反落警戒"})

        # 7. 赤三兵 / 黒三兵（三羽烏）
        p2_bull = p2["close"] >= p2["open"]
        if is_bull and p_bull and p2_bull and c["close"] > p["close"] > p2["close"] and body >= avg_range * 0.55 and p_body >= avg_range * 0.55:
            patterns.append({"date": c["date"], "name": "赤三兵", "bias": "bullish", "desc": "3本連続陽線で高値・安値切り上げ。上昇転換サイン"})
        elif (not is_bull) and (not p_bull) and (not p2_bull) and c["close"] < p["close"] < p2["close"] and body >= avg_range * 0.55 and p_body >= avg_range * 0.55:
            patterns.append({"date": c["date"], "name": "黒三兵（三羽烏）", "bias": "bearish", "desc": "3本連続陰線で切り下げ。下落トレンド警戒"})

        # 8. 明けの明星 / 宵の明星
        p2_body = abs(p2["close"] - p2["open"])
        p_rng = max(1e-6, p["high"] - p["low"])
        if (not p2_bull) and p2_body >= avg_range * 0.8 and (p_body / p_rng) <= 0.35 and is_bull and c["close"] > (p2["open"] + p2["close"]) / 2.0:
            patterns.append({"date": c["date"], "name": "明けの明星", "bias": "bullish", "desc": "大陰線→小足→大陽線の強い底打ち反転パターン"})
        elif p2_bull and p2_body >= avg_range * 0.8 and (p_body / p_rng) <= 0.35 and (not is_bull) and c["close"] < (p2["open"] + p2["close"]) / 2.0:
            patterns.append({"date": c["date"], "name": "宵の明星", "bias": "bearish", "desc": "大陽線→小足→大陰線の天井反転警戒パターン"})

    # Deduplicate by name keeping latest
    dedup: Dict[str, Dict[str, Any]] = {}
    for pat in patterns:
        dedup[pat["name"]] = pat
    return list(dedup.values())[-6:]


def _detect_pivots_and_patterns(candles: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Detect swing highs/lows, support/resistance/neckline, trendlines, and chart patterns."""
    n = len(candles)
    if n < 12:
        return {"support": None, "resistance": None, "neckline": None, "chart_patterns": [], "auto_lines": [], "fib_anchor": None}

    win = 3 if n >= 30 else 2
    swing_highs: List[Tuple[int, float, str]] = []
    swing_lows: List[Tuple[int, float, str]] = []
    for i in range(win, n - win):
        h = candles[i]["high"]
        l = candles[i]["low"]
        if all(h >= candles[j]["high"] for j in range(i - win, i + win + 1) if j != i):
            swing_highs.append((i, h, candles[i]["date"]))
        if all(l <= candles[j]["low"] for j in range(i - win, i + win + 1) if j != i):
            swing_lows.append((i, l, candles[i]["date"]))

    highs_all = [c["high"] for c in candles]
    lows_all = [c["low"] for c in candles]
    max_idx = max(range(n), key=lambda i: highs_all[i])
    min_idx = min(range(n), key=lambda i: lows_all[i])
    fib_anchor = {
        "high_idx": max_idx,
        "high_date": candles[max_idx]["date"],
        "high_price": round(highs_all[max_idx], 4),
        "low_idx": min_idx,
        "low_date": candles[min_idx]["date"],
        "low_price": round(lows_all[min_idx], 4),
    }

    last_close = candles[-1]["close"]
    supports = sorted([p for _, p, _ in swing_lows if p <= last_close * 1.01], reverse=True)
    resistances = sorted([p for _, p, _ in swing_highs if p >= last_close * 0.99])
    support = round(supports[0], 4) if supports else round(min(lows_all), 4)
    resistance = round(resistances[0], 4) if resistances else round(max(highs_all), 4)

    chart_patterns: List[Dict[str, Any]] = []
    auto_lines: List[Dict[str, Any]] = [
        {"type": "support", "label": f"サポート {support:,.1f}", "price_start": support, "price_end": support, "idx_start": 0, "idx_end": n - 1},
        {"type": "resistance", "label": f"レジスタンス {resistance:,.1f}", "price_start": resistance, "price_end": resistance, "idx_start": 0, "idx_end": n - 1},
    ]

    neckline: Optional[float] = None

    # Double Top / Double Bottom check
    if len(swing_highs) >= 2:
        h1_i, h1_p, _ = swing_highs[-2]
        h2_i, h2_p, _ = swing_highs[-1]
        if h2_i - h1_i >= 4 and abs(h1_p - h2_p) / max(h1_p, 1e-6) <= 0.035:
            mid_lows = [candles[k]["low"] for k in range(h1_i, h2_i + 1)]
            if mid_lows:
                nk = round(min(mid_lows), 4)
                if (min(h1_p, h2_p) - nk) / max(h1_p, 1e-6) >= 0.03:
                    neckline = nk
                    chart_patterns.append({
                        "name": "ダブルトップ（警戒）",
                        "bias": "bearish",
                        "neckline": nk,
                        "desc": f"2つの高値圏（{h1_p:,.1f} / {h2_p:,.1f}）を形成。ネックライン {nk:,.1f} 割れに注意。",
                    })
                    auto_lines.append({"type": "neckline", "label": f"ネックライン {nk:,.1f}", "price_start": nk, "price_end": nk, "idx_start": h1_i, "idx_end": n - 1})

    if len(swing_lows) >= 2:
        l1_i, l1_p, _ = swing_lows[-2]
        l2_i, l2_p, _ = swing_lows[-1]
        if l2_i - l1_i >= 4 and abs(l1_p - l2_p) / max(l1_p, 1e-6) <= 0.035:
            mid_highs = [candles[k]["high"] for k in range(l1_i, l2_i + 1)]
            if mid_highs:
                nk = round(max(mid_highs), 4)
                if (nk - max(l1_p, l2_p)) / max(nk, 1e-6) >= 0.03:
                    neckline = nk
                    chart_patterns.append({
                        "name": "ダブルボトム（底打ち）",
                        "bias": "bullish",
                        "neckline": nk,
                        "desc": f"2つの安値圏（{l1_p:,.1f} / {l2_p:,.1f}）で底堅い動き。ネックライン {nk:,.1f} 上抜けで上昇転換。",
                    })
                    auto_lines.append({"type": "neckline", "label": f"ネックライン {nk:,.1f}", "price_start": nk, "price_end": nk, "idx_start": l1_i, "idx_end": n - 1})

    # Triangle / Wedge / Trendline check
    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        h1_i, h1_p, _ = swing_highs[-2]
        h2_i, h2_p, _ = swing_highs[-1]
        l1_i, l1_p, _ = swing_lows[-2]
        l2_i, l2_p, _ = swing_lows[-1]
        h_slope = (h2_p - h1_p) / max(1, h2_i - h1_i)
        l_slope = (l2_p - l1_p) / max(1, l2_i - l1_i)
        h_flat = abs(h2_p - h1_p) / max(h1_p, 1e-6) <= 0.02
        l_flat = abs(l2_p - l1_p) / max(l1_p, 1e-6) <= 0.02

        if h_flat and l_slope > 0:
            chart_patterns.append({"name": "上昇トライアングル", "bias": "bullish", "desc": "上値水平・安値切り上げの三角保ち合い。上抜けブレイク期待。"})
        elif l_flat and h_slope < 0:
            chart_patterns.append({"name": "下降トライアングル", "bias": "bearish", "desc": "下値水平・高値切り下げの三角保ち合い。下抜け警戒。"})
        elif h_slope < 0 and l_slope > 0:
            chart_patterns.append({"name": "対称トライアングル（三角保ち合い）", "bias": "neutral", "desc": "高値切り下げ・安値切り上げでエネルギー収束中。放れ方向に注目。"})
        elif h_flat and l_flat:
            chart_patterns.append({"name": "レクタングル（ボックス圏）", "bias": "neutral", "desc": "上下の明確なレンジ内で推移中。ブレイクアウト待ち。"})

        # Add primary trendline
        if l_slope > 0:
            auto_lines.append({"type": "trendline", "label": "上昇トレンドライン", "price_start": l1_p, "price_end": l2_p, "idx_start": l1_i, "idx_end": l2_i})
        elif h_slope < 0:
            auto_lines.append({"type": "trendline", "label": "下降トレンドライン", "price_start": h1_p, "price_end": h2_p, "idx_start": h1_i, "idx_end": h2_i})

    return {
        "support": support,
        "resistance": resistance,
        "neckline": neckline,
        "chart_patterns": chart_patterns[:4],
        "auto_lines": auto_lines[:6],
        "fib_anchor": fib_anchor,
    }


def _analyze_slice(candles: List[Dict[str, Any]], label: str) -> Dict[str, Any]:
    if not candles:
        return {"label": label, "candles": [], "indicators": {}, "summary": {}}
    closes = [c["close"] for c in candles]
    sma5 = _sma(closes, 5)
    sma25 = _sma(closes, 25)
    sma75 = _sma(closes, 75)
    sma200 = _sma(closes, 200)
    wma5 = _wma(closes, 5)
    wma25 = _wma(closes, 25)
    wma75 = _wma(closes, 75)
    ema12 = _ema(closes, 12)
    ema26 = _ema(closes, 26)
    bb = _bollinger(closes, 20)
    atr14 = _atr(candles, 14)
    rsi14 = _rsi(closes, 14)
    macd = _macd(closes)
    ichi = _ichimoku(candles)
    obv = _obv(candles)
    stoch = _stochastic(candles, 14, 3, 3)
    mom10 = _momentum(closes, 10)
    cci20 = _cci(candles, 20)
    dmi14 = _dmi(candles, 14)
    willr14 = _williams_r(candles, 14)

    # Trend & Cross detection
    last_c = closes[-1]
    s5, s25, s75, s200 = sma5[-1], sma25[-1], sma75[-1], sma200[-1]
    crosses: List[Dict[str, str]] = []
    lookback = min(8, len(closes) - 1)
    for k in range(len(closes) - lookback, len(closes)):
        if k > 0 and sma5[k] and sma25[k] and sma5[k - 1] and sma25[k - 1]:
            if sma5[k - 1] <= sma25[k - 1] and sma5[k] > sma25[k]:
                crosses.append({"type": "GC", "label": "短期ゴールデンクロス (5×25)", "date": candles[k]["date"]})
            elif sma5[k - 1] >= sma25[k - 1] and sma5[k] < sma25[k]:
                crosses.append({"type": "DC", "label": "短期デッドクロス (5×25)", "date": candles[k]["date"]})
        if k > 0 and sma25[k] and sma75[k] and sma25[k - 1] and sma75[k - 1]:
            if sma25[k - 1] <= sma75[k - 1] and sma25[k] > sma75[k]:
                crosses.append({"type": "GC", "label": "中期ゴールデンクロス (25×75)", "date": candles[k]["date"]})
            elif sma25[k - 1] >= sma75[k - 1] and sma25[k] < sma75[k]:
                crosses.append({"type": "DC", "label": "中期デッドクロス (25×75)", "date": candles[k]["date"]})
        if k > 0 and macd["macd"][k] is not None and macd["signal"][k] is not None and macd["macd"][k - 1] is not None and macd["signal"][k - 1] is not None:
            if macd["macd"][k - 1] <= macd["signal"][k - 1] and macd["macd"][k] > macd["signal"][k]:
                crosses.append({"type": "GC", "label": "MACD ゴールデンクロス", "date": candles[k]["date"]})
            elif macd["macd"][k - 1] >= macd["signal"][k - 1] and macd["macd"][k] < macd["signal"][k]:
                crosses.append({"type": "DC", "label": "MACD デッドクロス", "date": candles[k]["date"]})

    # Trend regime
    pct_change = round(((last_c - closes[0]) / max(closes[0], 1e-6)) * 100.0, 2)
    if s5 and s25 and s75 and s5 > s25 > s75:
        trend = "強い上昇トレンド（パーフェクトオーダー）"
        trend_code = "up"
    elif s5 and s25 and s75 and s5 < s25 < s75:
        trend = "下降トレンド（逆パーフェクトオーダー）"
        trend_code = "down"
    elif pct_change >= 5.0 and (s25 is None or last_c >= s25):
        trend = "上昇トレンド"
        trend_code = "up"
    elif pct_change <= -5.0 and (s25 is None or last_c <= s25):
        trend = "下降トレンド"
        trend_code = "down"
    else:
        trend = "レンジ・保ち合い"
        trend_code = "range"

    candle_patterns = _detect_candlestick_patterns(candles)
    pivots = _detect_pivots_and_patterns(candles)

    # Volatility state
    bw_latest = bb["bandwidth_pct"][-1]
    vol_state = (
        "スクイーズ（ボラ縮小・放れ前兆）" if (bw_latest is not None and bw_latest < 8.0) else
        "エクスパンション（ボラ拡大・トレンド発生）" if (bw_latest is not None and bw_latest > 22.0) else
        "通常ボラティリティ"
    )

    return {
        "label": label,
        "count": len(candles),
        "candles": candles,
        "indicators": {
            "sma5": sma5,
            "sma25": sma25,
            "sma75": sma75,
            "sma200": sma200,
            "wma5": wma5,
            "wma25": wma25,
            "wma75": wma75,
            "ema12": ema12,
            "ema26": ema26,
            "bb": bb,
            "atr14": atr14,
            "rsi14": rsi14,
            "macd": macd,
            "ichimoku": ichi,
            "obv": obv,
            "stoch": stoch,
            "mom10": mom10,
            "cci20": cci20,
            "dmi14": dmi14,
            "willr14": willr14,
        },
        "summary": {
            "last_close": last_c,
            "period_return_pct": pct_change,
            "trend": trend,
            "trend_code": trend_code,
            "crosses": crosses[-4:],
            "rsi14": rsi14[-1],
            "atr14": _round_opt(atr14[-1], 2),
            "bb_bandwidth_pct": bw_latest,
            "volatility_state": vol_state,
            "support": pivots["support"],
            "resistance": pivots["resistance"],
            "neckline": pivots["neckline"],
            "candlestick_patterns": candle_patterns,
            "chart_patterns": pivots["chart_patterns"],
            "auto_lines": pivots["auto_lines"],
            "fib_anchor": pivots["fib_anchor"],
        },
    }


async def get_technical_chart_data(symbol: str, force_refresh: bool = False) -> Dict[str, Any]:
    """Fetch & compute full multi-timeframe technical chart data across 11 periods (5d..10y)."""
    sym = symbol.upper().strip()
    now = time.time()
    if not force_refresh and sym in _TECH_CACHE:
        ts, cached = _TECH_CACHE[sym]
        if now - ts < _TECH_CACHE_TTL_SEC:
            return cached

    hourly_5d, daily_5y, weekly_10y = await asyncio.gather(
        _fetch_yf_ohlcv(sym, "5d", "1h"),
        _fetch_yf_ohlcv(sym, "5y", "1d"),
        _fetch_yf_ohlcv(sym, "10y", "1wk"),
    )
    if not daily_5y:
        raise ValueError(f"銘柄「{sym}」の詳細OHLCVデータを取得できませんでした。")

    # Pre-compute indicators once per base series for speed
    pre_hourly = _analyze_slice(hourly_5d, "5日") if len(hourly_5d) >= 5 else None
    pre_daily = _analyze_slice(daily_5y, "日足")
    pre_weekly = _analyze_slice(weekly_10y, "週足") if len(weekly_10y) >= 20 else pre_daily

    def _extract_cross_markers_and_gaps(
        candles: List[Dict[str, Any]],
        ind: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        n = len(candles)
        markers: List[Dict[str, Any]] = []
        s5, s25, s75, s200 = ind["sma5"], ind["sma25"], ind["sma75"], ind["sma200"]
        pairs = [
            (s5, s25, "5x25", "短期GC(5×25)", "短期DC(5×25)"),
            (s25, s75, "25x75", "中期GC(25×75)", "中期DC(25×75)"),
            (s75, s200, "75x200", "長期GC(75×200)", "長期DC(75×200)"),
        ]
        for k in range(1, n):
            for fast, slow, pcode, gc_lbl, dc_lbl in pairs:
                if fast[k] is not None and slow[k] is not None and fast[k - 1] is not None and slow[k - 1] is not None:
                    if fast[k - 1] <= slow[k - 1] and fast[k] > slow[k]:
                        markers.append({
                            "idx": k,
                            "price": round((fast[k] + slow[k]) / 2.0, 4),
                            "type": "GC",
                            "pair": pcode,
                            "label": gc_lbl,
                            "date": candles[k]["date"],
                        })
                    elif fast[k - 1] >= slow[k - 1] and fast[k] < slow[k]:
                        markers.append({
                            "idx": k,
                            "price": round((fast[k] + slow[k]) / 2.0, 4),
                            "type": "DC",
                            "pair": pcode,
                            "label": dc_lbl,
                            "date": candles[k]["date"],
                        })
        gaps: List[Dict[str, Any]] = []
        for k in range(max(1, n - 30), n):
            prev_h, prev_l = candles[k - 1]["high"], candles[k - 1]["low"]
            cur_h, cur_l = candles[k]["high"], candles[k]["low"]
            if cur_l > prev_h * 1.012:
                gaps.append({"idx": k, "date": candles[k]["date"], "type": "gap_up", "label": "上窓（ギャップアップ）", "low": prev_h, "high": cur_l})
            elif cur_h < prev_l * 0.988:
                gaps.append({"idx": k, "date": candles[k]["date"], "type": "gap_down", "label": "下窓（ギャップダウン）", "low": cur_h, "high": prev_l})
        return markers[-8:], gaps[-4:]

    def _slice_from_pre(pre_analyzed: Dict[str, Any], bars: int, label: str) -> Dict[str, Any]:
        full_candles = pre_analyzed["candles"]
        ind = pre_analyzed["indicators"]
        if len(full_candles) <= bars:
            sliced_candles = full_candles
            sliced_ind = ind
        else:
            offset = len(full_candles) - bars
            sliced_candles = full_candles[offset:]
            sliced_ind = {
                "sma5": ind["sma5"][offset:],
                "sma25": ind["sma25"][offset:],
                "sma75": ind["sma75"][offset:],
                "sma200": ind["sma200"][offset:],
                "wma5": ind["wma5"][offset:],
                "wma25": ind["wma25"][offset:],
                "wma75": ind["wma75"][offset:],
                "ema12": ind["ema12"][offset:],
                "ema26": ind["ema26"][offset:],
                "bb": {k: v[offset:] for k, v in ind["bb"].items()},
                "atr14": ind["atr14"][offset:],
                "rsi14": ind["rsi14"][offset:],
                "macd": {k: v[offset:] for k, v in ind["macd"].items()},
                "ichimoku": {k: v[offset:] for k, v in ind["ichimoku"].items()},
                "obv": ind["obv"][offset:],
                "stoch": {k: v[offset:] for k, v in ind["stoch"].items()},
                "mom10": ind["mom10"][offset:],
                "cci20": ind["cci20"][offset:],
                "dmi14": {k: v[offset:] for k, v in ind["dmi14"].items()},
                "willr14": ind["willr14"][offset:],
            }

        # Local visible-window pivots, candlestick patterns, volume profile
        closes = [c["close"] for c in sliced_candles]
        last_c = closes[-1]
        pct_change = round(((last_c - closes[0]) / max(closes[0], 1e-6)) * 100.0, 2)
        s5, s25, s75 = sliced_ind["sma5"][-1], sliced_ind["sma25"][-1], sliced_ind["sma75"][-1]
        if s5 and s25 and s75 and s5 > s25 > s75:
            trend, trend_code = "強い上昇トレンド（パーフェクトオーダー）", "up"
        elif s5 and s25 and s75 and s5 < s25 < s75:
            trend, trend_code = "下降トレンド（逆パーフェクトオーダー）", "down"
        elif pct_change >= 5.0 and (s25 is None or last_c >= s25):
            trend, trend_code = "上昇トレンド", "up"
        elif pct_change <= -5.0 and (s25 is None or last_c <= s25):
            trend, trend_code = "下降トレンド", "down"
        else:
            trend, trend_code = "レンジ・保ち合い", "range"

        pivots = _detect_pivots_and_patterns(sliced_candles)
        candle_patterns = _detect_candlestick_patterns(sliced_candles)
        cross_markers, gaps = _extract_cross_markers_and_gaps(sliced_candles, sliced_ind)
        vol_profile = _volume_profile(sliced_candles, bins=16)

        vols = [c.get("volume") or 0 for c in sliced_candles]
        v5 = sum(vols[-5:]) / max(1, min(5, len(vols)))
        v20 = sum(vols[-20:]) / max(1, min(20, len(vols)))
        vol_ratio = round(v5 / v20, 2) if v20 > 0 else None

        obv_arr = sliced_ind["obv"]
        obv_trend = "横ばい"
        if len(obv_arr) >= 6:
            obv_diff = obv_arr[-1] - obv_arr[-6]
            if obv_diff > 0:
                obv_trend = "増加（買い蓄積）"
            elif obv_diff < 0:
                obv_trend = "減少（売り流出）"

        bw_latest = sliced_ind["bb"]["bandwidth_pct"][-1]
        vol_state = (
            "スクイーズ（ボラ縮小・放れ前兆）" if (bw_latest is not None and bw_latest < 8.0) else
            "エクスパンション（ボラ拡大・トレンド発生）" if (bw_latest is not None and bw_latest > 22.0) else
            "通常ボラティリティ"
        )

        # Recent crosses summary
        recent_crosses = [
            {"type": m["type"], "label": m["label"], "date": m["date"]}
            for m in cross_markers if m["idx"] >= max(0, len(sliced_candles) - 10)
        ][-4:]

        local_meta = {
            "last_close": last_c,
            "period_return_pct": pct_change,
            "trend": trend,
            "trend_code": trend_code,
            "crosses": recent_crosses,
            "rsi14": sliced_ind["rsi14"][-1],
            "atr14": _round_opt(sliced_ind["atr14"][-1], 2),
            "bb_bandwidth_pct": bw_latest,
            "volatility_state": vol_state,
            "adx14": sliced_ind["dmi14"]["adx"][-1],
            "plus_di": sliced_ind["dmi14"]["plus_di"][-1],
            "minus_di": sliced_ind["dmi14"]["minus_di"][-1],
            "stoch_k": sliced_ind["stoch"]["k"][-1],
            "stoch_d": sliced_ind["stoch"]["d"][-1],
            "cci20": sliced_ind["cci20"][-1],
            "williams_r": sliced_ind["willr14"][-1],
            "obv_trend": obv_trend,
            "poc_price": vol_profile["poc_price"],
            "volume_profile": vol_profile,
            "macd_latest": {
                "macd": _round_opt(sliced_ind["macd"]["macd"][-1], 2),
                "signal": _round_opt(sliced_ind["macd"]["signal"][-1], 2),
                "hist": _round_opt(sliced_ind["macd"]["hist"][-1], 2),
            },
            "sma_latest": {
                "sma5": _round_opt(sliced_ind["sma5"][-1], 2),
                "sma25": _round_opt(sliced_ind["sma25"][-1], 2),
                "sma75": _round_opt(sliced_ind["sma75"][-1], 2),
                "sma200": _round_opt(sliced_ind["sma200"][-1], 2),
            },
            "volume_ratio_5v20": vol_ratio,
            "support": pivots["support"],
            "resistance": pivots["resistance"],
            "neckline": pivots["neckline"],
            "candlestick_patterns": candle_patterns,
            "chart_patterns": pivots["chart_patterns"],
            "auto_lines": pivots["auto_lines"],
            "fib_anchor": pivots["fib_anchor"],
            "cross_markers": cross_markers,
            "gaps": gaps,
        }
        return {
            "label": label,
            "count": len(sliced_candles),
            "candles": sliced_candles,
            "indicators": sliced_ind,
            "summary": local_meta,
        }

    timeframes = {
        "5d": _slice_from_pre(pre_hourly if pre_hourly else pre_daily, 40 if pre_hourly else 5, "5日（1時間足）" if pre_hourly else "5日（日足）"),
        "2w": _slice_from_pre(pre_daily, 10, "10日（2週間・日足）"),
        "1m": _slice_from_pre(pre_daily, 22, "1か月（日足）"),
        "2m": _slice_from_pre(pre_daily, 44, "2か月（日足）"),
        "3m": _slice_from_pre(pre_daily, 65, "3か月（日足）"),
        "6m": _slice_from_pre(pre_daily, 130, "6か月（日足）"),
        "1y": _slice_from_pre(pre_daily, 250, "1年（日足）"),
        "2y": _slice_from_pre(pre_daily, 500, "2年（日足）"),
        "3y": _slice_from_pre(pre_weekly, 156, "3年（週足）"),
        "5y": _slice_from_pre(pre_weekly, 260, "5年（週足）"),
        "10y": _slice_from_pre(pre_weekly, 520, "10年（週足）"),
    }

    result = {
        "symbol": sym,
        "generated_at": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M"),
        "timeframes": timeframes,
    }
    _TECH_CACHE[sym] = (now, result)
    return result
