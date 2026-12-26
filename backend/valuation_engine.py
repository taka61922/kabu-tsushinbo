"""Multi-model intrinsic valuation & buy-price engine:
Answers 'Is it a buy right now?' and 'At what price is it a buy?' using 6 transparent models.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from .models import BuyVerdict, ValuationModelBreakdown
from .scoring_engine import get_dividend_yield_pct

# Approximate fallback FX rates to USD for reconciling financialCurrency vs trading currency (e.g., CNY financials on HKD stocks)
_APPROX_PER_USD: Dict[str, float] = {
    "USD": 1.0,
    "JPY": 152.0,
    "HKD": 7.78,
    "CNY": 7.25,
    "CNH": 7.25,
    "SGD": 1.34,
    "THB": 34.5,
    "MYR": 4.45,
    "IDR": 15800.0,
    "VND": 25400.0,
    "PHP": 58.0,
    "EUR": 0.92,
    "GBP": 0.79,
    "GBp": 79.0,
    "GBX": 79.0,
    "CHF": 0.89,
    "SEK": 10.8,
    "DKK": 6.9,
    "NOK": 11.1,
    "AUD": 1.55,
    "NZD": 1.72,
    "CAD": 1.40,
    "INR": 84.5,
    "TWD": 32.2,
    "KRW": 1380.0,
    "BRL": 6.0,
    "MXN": 20.0,
    "ZAR": 18.2,
}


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


def _fx_multiplier(from_curr: Optional[str], to_curr: Optional[str]) -> float:
    if not from_curr or not to_curr or from_curr == to_curr:
        return 1.0
    f_rate = _APPROX_PER_USD.get(from_curr) or _APPROX_PER_USD.get(from_curr.upper())
    t_rate = _APPROX_PER_USD.get(to_curr) or _APPROX_PER_USD.get(to_curr.upper())
    if f_rate and t_rate:
        return t_rate / f_rate
    return 1.0


def _round_price(price: Optional[float], currency: str) -> Optional[float]:
    if price is None or price <= 0:
        return None
    if currency in ("JPY", "IDR", "KRW"):
        return round(price, 0)
    return round(price, 2)


def _fmt_price(price: Optional[float], csym: str, currency: str) -> str:
    if price is None:
        return "N/A"
    if currency in ("JPY", "IDR", "KRW"):
        return f"{csym}{price:,.0f}"
    return f"{csym}{price:,.2f}"


def compute_buy_verdict(
    bundle: Dict[str, Any],
    settings: Dict[str, Any],
    overall_score: float,
) -> BuyVerdict:
    """Calculate fair value, target buy price (with margin of safety), and clear buy/wait verdict."""
    info = bundle["info"]
    derived = bundle["derived"]
    tech = bundle["technical"]
    market = bundle["market"]
    currency = bundle["currency"]
    fin_currency = info.get("financialCurrency") or currency
    csym = bundle["currency_symbol"]
    current_price = float(bundle["current_price"])

    rules = settings.get("valuation_rules", {})
    mos_pct = max(0.0, min(50.0, float(rules.get("margin_of_safety_pct", 15.0))))
    mos_factor = 1.0 - (mos_pct / 100.0)
    strong_mos_factor = max(0.45, 1.0 - ((mos_pct + 12.0) / 100.0))

    if market == "JP":
        base_per = float(rules.get("target_per_jp", 15.0))
    elif market == "US":
        base_per = float(rules.get("target_per_us", 22.0))
    else:
        base_per = float(rules.get("target_per_asia", 14.0))

    target_div_yield = max(0.5, float(rules.get("target_dividend_yield", 3.5)))
    dcf_discount = max(4.0, float(rules.get("dcf_discount_rate", 8.5))) / 100.0
    dcf_terminal = min(dcf_discount - 0.015, max(0.5, float(rules.get("dcf_terminal_growth", 2.0))) / 100.0)

    feps = _safe_float(info.get("forwardEps"))
    teps = _safe_float(info.get("trailingEps"))
    eps = feps if (feps is not None and feps > 0) else (teps if (teps is not None and teps > 0) else None)
    bps = _safe_float(info.get("bookValue"))
    roe = _safe_float(info.get("returnOnEquity"))
    rev_growth = _safe_float(info.get("revenueGrowth")) or 0.0
    earnings_growth = _safe_float(info.get("earningsGrowth"))

    # London Stock Exchange (.L) quotes prices in GBp (pence = 1/100 GBP) while EPS/BPS are often in GBP/USD
    if currency in ("GBp", "GBX") and current_price > 0:
        ref_pe = _safe_float(info.get("forwardPE")) or _safe_float(info.get("trailingPE"))
        if eps and ref_pe and ref_pe > 0:
            implied_eps = current_price / ref_pe
            if implied_eps / eps > 30.0:
                eps = implied_eps
        ref_pb = _safe_float(info.get("priceToBook"))
        if bps and ref_pb and ref_pb > 0:
            implied_bps = current_price / ref_pb
            if implied_bps / bps > 30.0:
                bps = implied_bps

    models: List[ValuationModelBreakdown] = []

    # 1. Growth-adjusted PER Model (予想PER基準)
    if rules.get("enable_per_model", True):
        if eps and eps > 0:
            # Adjust target PER modestly by growth rate (bounded between 0.7x and 1.6x of base_per)
            g_ref = earnings_growth if (earnings_growth is not None and -0.3 < earnings_growth < 0.8) else rev_growth
            growth_mult = max(0.75, min(1.55, 1.0 + g_ref * 1.1))
            adj_per = round(base_per * growth_mult, 1)
            fair = _round_price(eps * adj_per, currency)
            buy = _round_price(fair * mos_factor, currency) if fair else None
            models.append(
                ValuationModelBreakdown(
                    id="per_model",
                    name="成長調整PERモデル",
                    fair_price=fair,
                    buy_price=buy,
                    weight=0.28,
                    available=bool(fair),
                    formula=f"EPS({_fmt_price(eps, csym, currency)}) × 適正PER({adj_per:.1f}倍)",
                    note=f"市場基準PER {base_per:.0f}倍に成長率を加味",
                )
            )
        else:
            models.append(
                ValuationModelBreakdown(
                    id="per_model",
                    name="成長調整PERモデル",
                    available=False,
                    formula="EPS × 適正PER",
                    note="EPSが赤字または未取得のため対象外",
                )
            )

    # 2. PBR × ROE Justified Valuation (残余利益・ROE基準PBRモデル)
    if rules.get("enable_pbr_roe_model", True):
        if bps and bps > 0 and roe is not None and roe > 0.02:
            # Justified P/B = (ROE - g) / (r - g), capped reasonably to prevent distortion on ultra-asset-light stocks
            roe_clamped = min(roe, 0.35)
            justified_pbr = max(0.65, min(6.0, (roe_clamped - dcf_terminal) / max(0.03, dcf_discount - dcf_terminal)))
            fair = _round_price(bps * justified_pbr, currency)
            buy = _round_price(fair * mos_factor, currency) if fair else None
            # Lower weight when market P/B is vastly higher than asset-based value (e.g., pure SaaS/semis)
            current_pbr = current_price / bps
            w = 0.10 if current_pbr > 8.0 else 0.20
            models.append(
                ValuationModelBreakdown(
                    id="pbr_roe_model",
                    name="ROE連動PBRモデル",
                    fair_price=fair,
                    buy_price=buy,
                    weight=w,
                    available=bool(fair),
                    formula=f"BPS({_fmt_price(bps, csym, currency)}) × 適正PBR({justified_pbr:.2f}倍)",
                    note=f"ROE {roe*100:.1f}%・資本コスト {dcf_discount*100:.1f}% から算出",
                )
            )
        else:
            models.append(
                ValuationModelBreakdown(
                    id="pbr_roe_model",
                    name="ROE連動PBRモデル",
                    available=False,
                    formula="BPS × 適正PBR(ROE連動)",
                    note="BPSまたはROEが未取得・赤字のため対象外",
                )
            )

    # 3. Benjamin Graham Number (グレアム数：保守的バリュー基準)
    if rules.get("enable_graham_model", True):
        if eps and eps > 0 and bps and bps > 0:
            graham_val = math.sqrt(22.5 * eps * bps)
            fair = _round_price(graham_val, currency)
            buy = _round_price(fair * mos_factor, currency) if fair else None
            # Reduce weight for hyper-growth asset-light companies where book value is tiny
            w = 0.06 if (current_price / bps) > 6.0 else 0.14
            models.append(
                ValuationModelBreakdown(
                    id="graham_model",
                    name="グレアム数（保守的バリュー）",
                    fair_price=fair,
                    buy_price=buy,
                    weight=w,
                    available=bool(fair),
                    formula=f"√(22.5 × EPS({_fmt_price(eps, csym, currency)}) × BPS({_fmt_price(bps, csym, currency)}))",
                    note="PER15倍×PBR1.5倍を上限とする古典的安全基準",
                )
            )
        else:
            models.append(
                ValuationModelBreakdown(
                    id="graham_model",
                    name="グレアム数（保守的バリュー）",
                    available=False,
                    formula="√(22.5 × EPS × BPS)",
                    note="EPSまたはBPSが不足のため対象外",
                )
            )

    # 4. Simplified 2-Stage DCF Model (フリーキャッシュフロー割引モデル)
    if rules.get("enable_dcf", True):
        fcf_raw = _safe_float(info.get("freeCashflow")) or derived.get("latest_fcf")
        shares = _safe_float(info.get("sharesOutstanding"))
        if fcf_raw and fcf_raw > 0 and shares and shares > 0:
            fx = _fx_multiplier(fin_currency, currency)
            fcf_per_share = (fcf_raw * fx) / shares
            g_5y = max(0.01, min(0.18, rev_growth if rev_growth > 0 else 0.05))
            pv = 0.0
            cf = fcf_per_share
            for yr in range(1, 6):
                cf *= (1.0 + g_5y)
                pv += cf / ((1.0 + dcf_discount) ** yr)
            terminal_val = (cf * (1.0 + dcf_terminal)) / max(0.02, dcf_discount - dcf_terminal)
            pv += terminal_val / ((1.0 + dcf_discount) ** 5)
            # Sanity clamp vs current price (avoid wild outliers on one-off FCF spikes)
            if 0.2 * current_price <= pv <= 3.5 * current_price:
                fair = _round_price(pv, currency)
                buy = _round_price(fair * mos_factor, currency) if fair else None
                models.append(
                    ValuationModelBreakdown(
                        id="dcf_model",
                        name="簡易DCF（キャッシュフロー割引）",
                        fair_price=fair,
                        buy_price=buy,
                        weight=0.22,
                        available=bool(fair),
                        formula=f"1株FCF({_fmt_price(fcf_per_share, csym, currency)})・成長{g_5y*100:.1f}%・割引率{dcf_discount*100:.1f}%",
                        note="今後5年のFCF＋永久価値を現在価値に割引",
                    )
                )
            else:
                models.append(
                    ValuationModelBreakdown(
                        id="dcf_model",
                        name="簡易DCF（キャッシュフロー割引）",
                        available=False,
                        formula="5年FCF割引＋ターミナルバリュー",
                        note="一時的なFCF変動が大きく異常値のため除外",
                    )
                )
        else:
            models.append(
                ValuationModelBreakdown(
                    id="dcf_model",
                    name="簡易DCF（キャッシュフロー割引）",
                    available=False,
                    formula="5年FCF割引＋ターミナルバリュー",
                    note="FCF赤字または金融業等で未算出",
                )
            )

    # 5. Dividend Yield Target Model (配当利回り逆算モデル)
    if rules.get("enable_dividend_model", True):
        div_rate = _safe_float(info.get("dividendRate"))
        cur_div_yield = get_dividend_yield_pct(info, current_price)
        if div_rate and div_rate > 0 and cur_div_yield and cur_div_yield >= 1.5:
            fair = _round_price(div_rate / (target_div_yield / 100.0), currency)
            # For dividend model, fair IS the price achieving target yield; buy applies half MOS
            buy = _round_price(fair * (1.0 - (mos_pct * 0.5) / 100.0), currency) if fair else None
            models.append(
                ValuationModelBreakdown(
                    id="dividend_model",
                    name="配当利回り逆算モデル",
                    fair_price=fair,
                    buy_price=buy,
                    weight=0.14,
                    available=bool(fair),
                    formula=f"年間配当({_fmt_price(div_rate, csym, currency)}) ÷ 目標利回り({target_div_yield:.1f}%)",
                    note=f"現在利回り {cur_div_yield:.2f}% → 目標 {target_div_yield:.1f}% となる株価",
                )
            )
        else:
            models.append(
                ValuationModelBreakdown(
                    id="dividend_model",
                    name="配当利回り逆算モデル",
                    available=False,
                    formula="年間配当 ÷ 目標配当利回り",
                    note="無配または低配当グロース株のため対象外",
                )
            )

    # 6. Analyst Consensus Target Price (アナリスト目標株価)
    if rules.get("enable_analyst_model", True):
        target_mean = _safe_float(info.get("targetMeanPrice"))
        num_analysts = info.get("numberOfAnalystOpinions")
        if target_mean and target_mean > 0:
            fair = _round_price(target_mean, currency)
            buy = _round_price(fair * mos_factor, currency) if fair else None
            models.append(
                ValuationModelBreakdown(
                    id="analyst_model",
                    name="アナリスト目標株価コンセンサス",
                    fair_price=fair,
                    buy_price=buy,
                    weight=0.22,
                    available=bool(fair),
                    formula=f"平均目標株価 {_fmt_price(target_mean, csym, currency)}",
                    note=f"アナリスト {num_analysts or '?'} 名のコンセンサス予想",
                )
            )
        else:
            models.append(
                ValuationModelBreakdown(
                    id="analyst_model",
                    name="アナリスト目標株価コンセンサス",
                    available=False,
                    formula="アナリスト平均目標株価",
                    note="目標株価データ未収録",
                )
            )

    # Aggregate available models (robust weighted average with mild outlier damping)
    active = [m for m in models if m.available and m.fair_price is not None and m.fair_price > 0]
    fair_value: Optional[float] = None
    if active:
        prices = sorted(m.fair_price for m in active if m.fair_price is not None)
        median_p = prices[len(prices) // 2]
        w_sum = 0.0
        p_sum = 0.0
        for m in active:
            assert m.fair_price is not None
            # Dampen extreme outliers far from median (>2.2x or <0.4x)
            ratio = m.fair_price / max(median_p, 1e-6)
            damp = 0.45 if (ratio > 2.2 or ratio < 0.4) else 1.0
            eff_w = m.weight * damp
            w_sum += eff_w
            p_sum += m.fair_price * eff_w
        if w_sum > 0:
            fair_value = _round_price(p_sum / w_sum, currency)

    # Fallback using 200-day SMA if no fundamental models were available
    sma200 = tech.get("sma_200")
    low52 = tech.get("low_52w")
    high52 = tech.get("high_52w")
    if fair_value is None and sma200 and sma200 > 0:
        fair_value = _round_price(sma200, currency)

    target_buy_price = _round_price(fair_value * mos_factor, currency) if fair_value else None
    strong_buy_price = _round_price(fair_value * strong_mos_factor, currency) if fair_value else None
    sell_target_price = _round_price(fair_value * 1.20, currency) if fair_value else None

    upside_to_fair_pct: Optional[float] = None
    gap_to_buy_pct: Optional[float] = None
    if fair_value and current_price > 0:
        upside_to_fair_pct = round(((fair_value / current_price) - 1.0) * 100.0, 1)
    if target_buy_price and current_price > 0:
        # Negative means current price is ABOVE buy target (needs to drop by X%)
        # Positive means current price is BELOW buy target (already discounted by X%)
        gap_to_buy_pct = round(((target_buy_price / current_price) - 1.0) * 100.0, 1)

    # Determine Verdict combining valuation AND overall quality (prevent value traps!)
    if fair_value is None or target_buy_price is None or strong_buy_price is None:
        verdict_code = "INSUFFICIENT"
        verdict_label = "判定保留（データ不足）"
        action_headline = "適正株価の算出に必要な財務データが不足しています"
        action_detail = "直近決算・開示情報を確認のうえ、テクニカル支持線を目安に判断してください。"
    elif overall_score < 45:
        # Low quality company -> warn against value trap even if optically cheap
        verdict_code = "OVERVALUED" if current_price > target_buy_price else "HOLD_WAIT"
        verdict_label = "様子見・慎重検討（質に課題）"
        action_headline = f"通信簿スコア({overall_score:.0f}点)が低めのため見送り推奨。狙うなら {_fmt_price(strong_buy_price, csym, currency)} 以下"
        action_detail = (
            f"理論適正株価は {_fmt_price(fair_value, csym, currency)} ですが、業績・財務の総合評価が低いためバリュートラップに注意が必要です。"
            f"大幅な安全域を取れる {_fmt_price(strong_buy_price, csym, currency)} 以下でのみ検討してください。"
        )
    elif current_price <= strong_buy_price:
        verdict_code = "STRONG_BUY"
        verdict_label = "いま強気買い圏！"
        action_headline = f"現在は大幅な割安水準！いますぐ買い検討OK（目安 {_fmt_price(target_buy_price, csym, currency)} 以下クリア）"
        action_detail = (
            f"現在株価 {_fmt_price(current_price, csym, currency)} は推計適正株価 {_fmt_price(fair_value, csym, currency)} より "
            f"{abs(upside_to_fair_pct or 0):.1f}% 割安で、安全域 {mos_pct:.0f}% を大きく上回る絶好のエントリー水準です。"
        )
    elif current_price <= target_buy_price:
        verdict_code = "BUY"
        verdict_label = "いま買い検討OK"
        action_headline = f"現在は買い目安（{_fmt_price(target_buy_price, csym, currency)}）以下！分割買いでエントリー検討"
        action_detail = (
            f"現在株価 {_fmt_price(current_price, csym, currency)} は安全域 {mos_pct:.0f}% を確保した買い水準に入っています。"
            f"さらに引きつけるなら強気買いライン {_fmt_price(strong_buy_price, csym, currency)} での買い増しが有効です。"
        )
    elif current_price <= fair_value * 1.08:
        drop_needed = round(((current_price - target_buy_price) / current_price) * 100.0, 1)
        verdict_code = "HOLD_WAIT"
        verdict_label = "適正圏・押し目待ち"
        action_headline = f"現在は適正水準。{_fmt_price(target_buy_price, csym, currency)} 以下（あと -{drop_needed:.1f}%）まで待つのが理想"
        action_detail = (
            f"推計適正株価 {_fmt_price(fair_value, csym, currency)} に近い価格帯です。"
            f"安全域 {mos_pct:.0f}% を確保するなら {_fmt_price(target_buy_price, csym, currency)} 以下への押し目、または下記の「買いの月」を狙う戦略がおすすめです。"
        )
    else:
        drop_needed = round(((current_price - target_buy_price) / current_price) * 100.0, 1)
        over_pct = round(((current_price / fair_value) - 1.0) * 100.0, 1)
        verdict_code = "OVERVALUED"
        verdict_label = "割高圏・見送り推奨"
        action_headline = f"現在は割高（+{over_pct:.1f}%）。{_fmt_price(target_buy_price, csym, currency)} 以下（-{drop_needed:.1f}%調整）なら買い"
        action_detail = (
            f"現在株価 {_fmt_price(current_price, csym, currency)} は複数モデル統合の適正株価 {_fmt_price(fair_value, csym, currency)} を上回っています。"
            f"高値掴みを避け、{_fmt_price(target_buy_price, csym, currency)} 以下（強気買いは {_fmt_price(strong_buy_price, csym, currency)} 以下）まで引きつけましょう。"
        )

    return BuyVerdict(
        current_price=current_price,
        currency=currency,
        currency_symbol=csym,
        fair_value=fair_value,
        target_buy_price=target_buy_price,
        strong_buy_price=strong_buy_price,
        sell_target_price=sell_target_price,
        margin_of_safety_pct=mos_pct,
        upside_to_fair_pct=upside_to_fair_pct,
        gap_to_buy_pct=gap_to_buy_pct,
        verdict_code=verdict_code,
        verdict_label=verdict_label,
        action_headline=action_headline,
        action_detail=action_detail,
        price_zones={
            "strong_buy": strong_buy_price,
            "target_buy": target_buy_price,
            "fair_value": fair_value,
            "sell_target": sell_target_price,
            "low_52w": _round_price(low52, currency),
            "high_52w": _round_price(high52, currency),
            "sma_200": _round_price(sma200, currency),
        },
        models=models,
        technical_context={
            "sma_50": _round_price(tech.get("sma_50"), currency),
            "sma_200": _round_price(sma200, currency),
            "high_52w": _round_price(high52, currency),
            "low_52w": _round_price(low52, currency),
            "rsi_14": tech.get("rsi_14"),
            "volatility_annual_pct": tech.get("volatility_annual_pct"),
        },
    )
