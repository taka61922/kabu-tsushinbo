"""Four-pillar stock report card (通信簿) scoring engine:
① 業績（稼ぐ力） -> ② 財務（安全性） -> ③ 株価指標（割安・割高） -> ④ 開示・ニュース（変化）
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from .models import MetricItem, NewsDisclosureItem, PillarScore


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


def _clamp(val: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, val))


def _piecewise_score(val: float, points: List[Tuple[float, float]]) -> float:
    """Linearly interpolate a 0-100 score across sorted (metric_value, score) control points."""
    if val <= points[0][0]:
        return points[0][1]
    if val >= points[-1][0]:
        return points[-1][1]
    for i in range(len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        if x0 <= val <= x1:
            if x1 == x0:
                return y1
            ratio = (val - x0) / (x1 - x0)
            return y0 + ratio * (y1 - y0)
    return 50.0


def score_to_grade(score: float) -> Tuple[str, int]:
    """Convert 0-100 score into (Grade S/A/B/C/D, 5-point school rating 1-5)."""
    if score >= 84:
        return "S", 5
    if score >= 71:
        return "A", 4
    if score >= 56:
        return "B", 3
    if score >= 42:
        return "C", 2
    return "D", 1


def score_to_status(score: Optional[float]) -> str:
    if score is None:
        return "na"
    if score >= 82:
        return "excellent"
    if score >= 66:
        return "good"
    if score >= 48:
        return "neutral"
    if score >= 32:
        return "caution"
    return "weak"


def get_dividend_yield_pct(info: Dict[str, Any], current_price: float) -> Optional[float]:
    """Reliably compute dividend yield in % across yfinance versions."""
    div_rate = _safe_float(info.get("dividendRate"))
    if div_rate is not None and current_price > 0:
        calc = (div_rate / current_price) * 100.0
        if 0 <= calc <= 35:
            return round(calc, 2)
    raw = _safe_float(info.get("dividendYield"))
    if raw is None:
        return None
    # yfinance 1.x returns percentage directly (e.g., 2.82); older versions returned decimal (0.0282)
    if 0 < raw < 0.25:
        return round(raw * 100.0, 2)
    if 0 <= raw <= 35:
        return round(raw, 2)
    return None


def _weighted_pillar_score(items: List[Tuple[MetricItem, float]]) -> float:
    total_w = 0.0
    total_s = 0.0
    for item, weight in items:
        if item.status == "na":
            continue
        total_w += weight
        total_s += item.score * weight
    if total_w <= 0:
        return 50.0
    return round(_clamp(total_s / total_w), 1)


def _format_large_currency(val: Optional[float], currency: str, symbol: str) -> str:
    if val is None:
        return "—"
    abs_v = abs(val)
    sign = "-" if val < 0 else ""
    if currency == "JPY":
        if abs_v >= 1e12:
            return f"{sign}{symbol}{abs_v / 1e12:.2f}兆"
        if abs_v >= 1e8:
            return f"{sign}{symbol}{abs_v / 1e8:.1f}億"
        return f"{sign}{symbol}{abs_v:,.0f}"
    if abs_v >= 1e12:
        return f"{sign}{symbol}{abs_v / 1e12:.2f}T"
    if abs_v >= 1e9:
        return f"{sign}{symbol}{abs_v / 1e9:.2f}B"
    if abs_v >= 1e6:
        return f"{sign}{symbol}{abs_v / 1e6:.1f}M"
    return f"{sign}{symbol}{abs_v:,.0f}"


def _build_earnings_pillar(bundle: Dict[str, Any], settings: Dict[str, Any], weight_pct: float) -> PillarScore:
    """① 業績（稼ぐ力）"""
    info = bundle["info"]
    derived = bundle["derived"]
    val_rules = settings.get("valuation_rules", {})
    target_roe = float(val_rules.get("target_roe", 12.0))
    currency = bundle["currency"]
    csym = bundle["currency_symbol"]

    items: List[Tuple[MetricItem, float]] = []
    highlights: List[str] = []
    warnings: List[str] = []

    # 1. Revenue Growth (YoY or 3Y CAGR)
    rev_growth_raw = _safe_float(info.get("revenueGrowth"))
    rev_growth_pct = round(rev_growth_raw * 100.0, 1) if rev_growth_raw is not None else derived.get("revenue_cagr_pct")
    if rev_growth_pct is not None:
        sc = _piecewise_score(rev_growth_pct, [(-15, 10), (-5, 30), (0, 48), (5, 65), (12, 82), (25, 96), (40, 100)])
        cmt = "力強い増収ペース" if rev_growth_pct >= 10 else ("堅調な増収" if rev_growth_pct >= 3 else ("横ばい圏" if rev_growth_pct >= -2 else "減収傾向に注意"))
        if rev_growth_pct >= 12:
            highlights.append(f"売上成長率 {rev_growth_pct:+.1f}% と高い成長力")
        elif rev_growth_pct < -5:
            warnings.append(f"売上が {rev_growth_pct:.1f}% と減収基調")
        items.append((MetricItem(key="revenue_growth", label="売上高成長率", value=rev_growth_pct, formatted=f"{rev_growth_pct:+.1f}%", benchmark="目標 +5%以上", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 22))
    else:
        items.append((MetricItem(key="revenue_growth", label="売上高成長率", value=None, formatted="N/A", benchmark="目標 +5%以上", score=50, status="na", comment="データ取得不可"), 0))

    # 2. Operating Margin
    op_margin_raw = _safe_float(info.get("operatingMargins"))
    op_margin_pct = round(op_margin_raw * 100.0, 1) if op_margin_raw is not None else None
    if op_margin_pct is not None:
        sc = _piecewise_score(op_margin_pct, [(-5, 8), (0, 22), (5, 48), (10, 68), (18, 84), (30, 96), (45, 100)])
        cmt = "圧倒的な高収益体質" if op_margin_pct >= 20 else ("優良な利益率" if op_margin_pct >= 10 else ("標準的な利益率" if op_margin_pct >= 5 else "利益率が低め"))
        if op_margin_pct >= 18:
            highlights.append(f"営業利益率 {op_margin_pct:.1f}% の高収益ビジネス")
        elif op_margin_pct < 3:
            warnings.append(f"営業利益率が {op_margin_pct:.1f}% と低水準")
        items.append((MetricItem(key="operating_margin", label="営業利益率", value=op_margin_pct, formatted=f"{op_margin_pct:.1f}%", benchmark="優良 10%以上", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 22))
    else:
        items.append((MetricItem(key="operating_margin", label="営業利益率", value=None, formatted="N/A", benchmark="優良 10%以上", score=50, status="na", comment="データ取得不可"), 0))

    # 3. ROE (Return on Equity)
    roe_raw = _safe_float(info.get("returnOnEquity"))
    roe_pct = round(roe_raw * 100.0, 1) if roe_raw is not None else None
    if roe_pct is not None:
        # Adjust gently around user's target_roe
        adj = target_roe - 12.0
        sc = _piecewise_score(roe_pct, [(-5, 10), (0, 22), (5 + adj * 0.3, 45), (10 + adj * 0.6, 68), (15 + adj, 84), (25 + adj, 96), (35 + adj, 100)])
        cmt = "資本効率が非常に優秀" if roe_pct >= target_roe * 1.25 else ("目標ROE水準をクリア" if roe_pct >= target_roe else ("合格圏内" if roe_pct >= 8 else "資本効率の改善余地あり"))
        if roe_pct >= 15:
            highlights.append(f"ROE {roe_pct:.1f}% で高い資本効率")
        elif roe_pct < 6:
            warnings.append(f"ROE {roe_pct:.1f}% と資本効率が低め")
        items.append((MetricItem(key="roe", label="ROE（自己資本利益率）", value=roe_pct, formatted=f"{roe_pct:.1f}%", benchmark=f"設定目標 {target_roe:.0f}%以上", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 22))
    else:
        items.append((MetricItem(key="roe", label="ROE（自己資本利益率）", value=None, formatted="N/A", benchmark=f"設定目標 {target_roe:.0f}%以上", score=50, status="na", comment="金融機関・データ未収録等"), 0))

    # 4. Earnings / EPS Growth
    eg_raw = _safe_float(info.get("earningsGrowth"))
    eg_pct = round(eg_raw * 100.0, 1) if eg_raw is not None else None
    if eg_pct is None:
        teps = _safe_float(info.get("trailingEps"))
        feps = _safe_float(info.get("forwardEps"))
        if teps and feps and teps > 0:
            eg_pct = round(((feps / teps) - 1.0) * 100.0, 1)
    if eg_pct is not None:
        sc = _piecewise_score(eg_pct, [(-30, 12), (-10, 32), (0, 50), (8, 70), (18, 86), (35, 98)])
        cmt = "利益成長が加速" if eg_pct >= 15 else ("増益基調を維持" if eg_pct >= 3 else ("利益は横ばい〜微減" if eg_pct >= -10 else "大幅減益に警戒"))
        if eg_pct < -15:
            warnings.append(f"利益成長率が {eg_pct:.1f}% と減益トレンド")
        items.append((MetricItem(key="earnings_growth", label="利益・EPS成長率", value=eg_pct, formatted=f"{eg_pct:+.1f}%", benchmark="目標 +8%以上", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 18))
    else:
        items.append((MetricItem(key="earnings_growth", label="利益・EPS成長率", value=None, formatted="N/A", benchmark="目標 +8%以上", score=50, status="na", comment="データ取得不可"), 0))

    # 5. Free Cash Flow / Operating Cash Flow generation
    fcf = _safe_float(info.get("freeCashflow")) or derived.get("latest_fcf")
    ocf = _safe_float(info.get("operatingCashflow")) or derived.get("latest_ocf")
    rev = _safe_float(info.get("totalRevenue"))
    if fcf is not None:
        if rev and rev > 0:
            fcf_margin = round((fcf / rev) * 100.0, 1)
            sc = _piecewise_score(fcf_margin, [(-10, 15), (0, 38), (5, 65), (12, 84), (22, 98)])
            fmt = f"{_format_large_currency(fcf, currency, csym)} ({fcf_margin:+.1f}%)"
        else:
            sc = 78.0 if fcf > 0 else 28.0
            fmt = _format_large_currency(fcf, currency, csym)
        cmt = "豊富なキャッシュ創出力" if sc >= 75 else ("フリーCFは黒字確保" if fcf > 0 else "FCFがマイナス（投資先行または資金流出）")
        if fcf > 0 and sc >= 80:
            highlights.append("高いフリーキャッシュフロー創出力")
        elif fcf < 0:
            warnings.append("フリーキャッシュフローが赤字")
        items.append((MetricItem(key="fcf", label="フリーキャッシュフロー", value=fcf, formatted=fmt, benchmark="黒字・売上比5%以上", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 16))
    elif ocf is not None:
        sc = 74.0 if ocf > 0 else 25.0
        items.append((MetricItem(key="ocf", label="営業キャッシュフロー", value=ocf, formatted=_format_large_currency(ocf, currency, csym), benchmark="営業CF黒字", score=sc, status=score_to_status(sc), comment="本業からの現金収入が黒字" if ocf > 0 else "営業CFがマイナス"), 14))
    else:
        items.append((MetricItem(key="fcf", label="フリーキャッシュフロー", value=None, formatted="N/A", benchmark="黒字確保", score=50, status="na", comment="金融系等で未集計"), 0))

    score = _weighted_pillar_score(items)
    grade, rating_5 = score_to_grade(score)
    summary = (
        "高い収益性と成長力を兼ね備えた「稼ぐ力」トップクラスの水準です。" if score >= 82 else
        "本業の収益力と成長バランスが良好で、堅実に利益を積み上げています。" if score >= 68 else
        "標準的な業績水準です。成長率や利益率のさらなる伸びしろに注目です。" if score >= 52 else
        "業績モメンタムや利益率に課題が見られます。回復の兆しを確認したい局面です。"
    )
    return PillarScore(
        id="earnings",
        title="① 業績（稼ぐ力）",
        subtitle="成長性・利益率・資本効率・キャッシュ創出力",
        score=score,
        grade=grade,
        rating_5=rating_5,
        weight_pct=weight_pct,
        summary=summary,
        metrics=[m for m, _ in items],
        highlights=highlights,
        warnings=warnings,
    )


def _build_financial_pillar(bundle: Dict[str, Any], settings: Dict[str, Any], weight_pct: float) -> PillarScore:
    """② 財務（安全性）"""
    info = bundle["info"]
    derived = bundle["derived"]
    sector = (bundle.get("sector") or "").lower()
    is_financial_sector = any(k in sector for k in ["financial", "bank", "insurance", "銀行", "保険", "金融"])

    items: List[Tuple[MetricItem, float]] = []
    highlights: List[str] = []
    warnings: List[str] = []

    # 1. Equity Ratio (自己資本比率)
    eq_ratio = derived.get("equity_ratio_pct")
    if eq_ratio is not None:
        if is_financial_sector:
            sc = _piecewise_score(eq_ratio, [(3, 30), (6, 55), (10, 78), (15, 92)])
            bench = "金融業目安 8%以上"
        else:
            sc = _piecewise_score(eq_ratio, [(10, 15), (20, 35), (35, 58), (50, 78), (65, 92), (80, 98)])
            bench = "安全目安 40%以上"
        cmt = "盤石な自己資本基盤" if sc >= 78 else ("健全な財務体質" if sc >= 58 else "レバレッジが高め")
        if not is_financial_sector and eq_ratio >= 55:
            highlights.append(f"自己資本比率 {eq_ratio:.1f}% の盤石な財務基盤")
        elif not is_financial_sector and eq_ratio < 25:
            warnings.append(f"自己資本比率が {eq_ratio:.1f}% とやや低水準")
        items.append((MetricItem(key="equity_ratio", label="自己資本比率", value=eq_ratio, formatted=f"{eq_ratio:.1f}%", benchmark=bench, score=round(sc, 1), status=score_to_status(sc), comment=cmt), 28))
    else:
        items.append((MetricItem(key="equity_ratio", label="自己資本比率", value=None, formatted="N/A", benchmark="安全目安 40%以上", score=50, status="na", comment="貸借対照表データ未取得"), 0))

    # 2. Debt-to-Equity Ratio (有利子負債比率 %)
    de_pct = _safe_float(info.get("debtToEquity"))
    if de_pct is not None and not is_financial_sector:
        sc = _piecewise_score(de_pct, [(0, 98), (30, 88), (60, 74), (100, 56), (160, 36), (250, 15)])
        cmt = "借入極めて少なく超健全" if de_pct <= 35 else ("適切な負債コントロール" if de_pct <= 90 else ("有利子負債がやや多め" if de_pct <= 150 else "高負債体質に注意"))
        if de_pct <= 30:
            highlights.append(f"D/Eレシオ {de_pct:.1f}% の低借入経営")
        elif de_pct > 150:
            warnings.append(f"有利子負債比率 (D/E) が {de_pct:.0f}% と高水準")
        items.append((MetricItem(key="debt_to_equity", label="有利子負債比率 (D/E)", value=round(de_pct, 1), formatted=f"{de_pct:.1f}%", benchmark="優良 100%未満", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 24))
    elif de_pct is not None and is_financial_sector:
        items.append((MetricItem(key="debt_to_equity", label="有利子負債比率 (D/E)", value=round(de_pct, 1), formatted=f"{de_pct:.1f}%", benchmark="金融業は構造上高め", score=65.0, status="neutral", comment="金融業のため参考値として中立評価"), 10))
    else:
        items.append((MetricItem(key="debt_to_equity", label="有利子負債比率 (D/E)", value=None, formatted="N/A", benchmark="優良 100%未満", score=50, status="na", comment="データ取得不可"), 0))

    # 3. Current Ratio (流動比率)
    cr = _safe_float(info.get("currentRatio"))
    if cr is not None and not is_financial_sector:
        cr_pct = round(cr * 100.0, 1)
        sc = _piecewise_score(cr_pct, [(70, 15), (100, 42), (130, 64), (180, 82), (250, 95)])
        cmt = "短期的な支払い能力は盤石" if cr_pct >= 180 else ("短期資金繰りは安定" if cr_pct >= 120 else "短期流動性にやや注意")
        if cr_pct < 100:
            warnings.append(f"流動比率 {cr_pct:.0f}%（100%割れ）")
        items.append((MetricItem(key="current_ratio", label="流動比率", value=cr_pct, formatted=f"{cr_pct:.0f}%", benchmark="安全目安 150%以上", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 20))
    else:
        items.append((MetricItem(key="current_ratio", label="流動比率", value=None, formatted="N/A", benchmark="安全目安 150%以上", score=50, status="na", comment="金融業または未取得"), 0))

    # 4. Net Cash vs Total Debt (実質無借金判定)
    total_cash = _safe_float(info.get("totalCash")) or derived.get("latest_cash")
    total_debt = _safe_float(info.get("totalDebt")) or derived.get("latest_debt")
    if total_cash is not None and total_debt is not None and not is_financial_sector:
        net_cash = total_cash - total_debt
        ratio = total_cash / max(total_debt, 1.0) if total_debt > 0 else 5.0
        sc = _piecewise_score(min(ratio, 3.0), [(0.1, 20), (0.3, 40), (0.7, 62), (1.0, 82), (1.8, 96)])
        tag = "実質無借金（ネットキャッシュ）" if net_cash >= 0 else "ネット有利子負債あり"
        if net_cash >= 0:
            highlights.append("手元現金が有利子負債を上回る「実質無借金」経営")
        items.append((MetricItem(key="net_cash", label="現金 vs 有利子負債", value=round(ratio, 2), formatted=f"現金倍率 {ratio:.2f}倍", benchmark="1.0倍以上で実質無借金", score=round(sc, 1), status=score_to_status(sc), comment=tag), 18))
    else:
        items.append((MetricItem(key="net_cash", label="現金 vs 有利子負債", value=None, formatted="N/A", benchmark="1.0倍以上で実質無借金", score=50, status="na", comment="金融業または未取得"), 0))

    # 5. Payout Ratio Sustainability / Interest Coverage
    icr = derived.get("interest_coverage")
    payout_raw = _safe_float(info.get("payoutRatio"))
    if icr is not None and not is_financial_sector:
        sc = _piecewise_score(icr, [(1, 15), (3, 45), (8, 72), (15, 88), (30, 98)])
        items.append((MetricItem(key="interest_coverage", label="インタレスト・カバレッジ", value=icr, formatted=f"{icr:.1f}倍", benchmark="安全目安 5倍以上", score=round(sc, 1), status=score_to_status(sc), comment="利払い余力は十分" if icr >= 8 else ("問題なし" if icr >= 3 else "利払い負担に注意")), 10))
    elif payout_raw is not None:
        payout_pct = round(payout_raw * 100.0, 1)
        if 15 <= payout_pct <= 55:
            sc = 82.0
            cmt = "無理のない持続可能な配当性向"
        elif payout_pct < 15:
            sc = 72.0
            cmt = "内部留保重視で財務余力あり"
        elif payout_pct <= 80:
            sc = 58.0
            cmt = "株主還元高め（減配リスク要確認）"
        else:
            sc = 30.0
            cmt = "配当性向が過大（タコ足配当注意）"
            warnings.append(f"配当性向 {payout_pct:.0f}% と負担重め")
        items.append((MetricItem(key="payout_ratio", label="配当性向（持続性）", value=payout_pct, formatted=f"{payout_pct:.1f}%", benchmark="健全目安 20〜55%", score=sc, status=score_to_status(sc), comment=cmt), 10))

    score = _weighted_pillar_score(items)
    grade, rating_5 = score_to_grade(score)
    summary = (
        "財務健全性が極めて高く、不況耐性・倒産リスクの低さは折り紙付きです。" if score >= 80 else
        "全体として安定した財務バランスを保っており、中長期保有にも安心感があります。" if score >= 65 else
        "財務面は標準的ですが、借入水準や資金繰り動向は定期的に確認しましょう。" if score >= 50 else
        "負債比率や短期流動性にやや懸念があります。金利上昇局面では注意が必要です。"
    )
    return PillarScore(
        id="financial",
        title="② 財務（安全性）",
        subtitle="自己資本・有利子負債・手元現金・支払い余力",
        score=score,
        grade=grade,
        rating_5=rating_5,
        weight_pct=weight_pct,
        summary=summary,
        metrics=[m for m, _ in items],
        highlights=highlights,
        warnings=warnings,
    )


def _build_valuation_pillar(bundle: Dict[str, Any], settings: Dict[str, Any], weight_pct: float) -> PillarScore:
    """③ 株価指標（割安・割高）"""
    info = bundle["info"]
    tech = bundle["technical"]
    market = bundle["market"]
    current_price = bundle["current_price"]
    val_rules = settings.get("valuation_rules", {})

    if market == "JP":
        target_per = float(val_rules.get("target_per_jp", 15.0))
    elif market == "US":
        target_per = float(val_rules.get("target_per_us", 22.0))
    else:
        target_per = float(val_rules.get("target_per_asia", 14.0))
    target_pbr = float(val_rules.get("target_pbr", 1.5))
    target_div = float(val_rules.get("target_dividend_yield", 3.5))

    items: List[Tuple[MetricItem, float]] = []
    highlights: List[str] = []
    warnings: List[str] = []

    # 1. PER (Prefer Forward PER if sensible, else Trailing PER)
    fpe = _safe_float(info.get("forwardPE"))
    tpe = _safe_float(info.get("trailingPE"))
    per = fpe if (fpe is not None and 1.0 <= fpe <= 200.0) else (tpe if (tpe is not None and 1.0 <= tpe <= 200.0) else None)
    per_label = "予想PER" if (per is not None and per == fpe) else "実績PER"
    if per is not None:
        ratio = per / max(target_per, 5.0)
        sc = _piecewise_score(ratio, [(0.45, 96), (0.7, 86), (1.0, 68), (1.4, 46), (2.0, 26), (3.0, 12)])
        cmt = "基準より明確に割安" if ratio <= 0.78 else ("適正〜やや割安圏" if ratio <= 1.1 else ("成長期待織り込み（やや割高）" if ratio <= 1.6 else "割高感あり"))
        if ratio <= 0.75:
            highlights.append(f"{per_label} {per:.1f}倍と収益対比で割安水準")
        elif ratio >= 1.8:
            warnings.append(f"{per_label} {per:.1f}倍と高評価・割高圏")
        items.append((MetricItem(key="per", label=per_label, value=round(per, 1), formatted=f"{per:.1f}倍", benchmark=f"設定基準 {target_per:.0f}倍以下", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 30))
    else:
        items.append((MetricItem(key="per", label="PER", value=None, formatted="N/A", benchmark=f"設定基準 {target_per:.0f}倍以下", score=35.0, status="caution", comment="赤字または予想PER未算出"), 15))

    # 2. PBR
    pbr = _safe_float(info.get("priceToBook"))
    if pbr is not None and pbr > 0:
        ratio = pbr / max(target_pbr, 0.5)
        sc = _piecewise_score(ratio, [(0.4, 95), (0.75, 82), (1.0, 68), (1.8, 48), (3.5, 30), (8.0, 16)])
        cmt = "解散価値近辺の強い割安感" if pbr <= 1.0 else ("適正な純資産倍率" if ratio <= 1.2 else "ブランド・成長プレミアム込み")
        if pbr <= 1.0:
            highlights.append(f"PBR {pbr:.2f}倍（1倍割れ・資産バリュー魅力）")
        items.append((MetricItem(key="pbr", label="PBR（株価純資産倍率）", value=round(pbr, 2), formatted=f"{pbr:.2f}倍", benchmark=f"設定基準 {target_pbr:.1f}倍以下", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 22))
    else:
        items.append((MetricItem(key="pbr", label="PBR", value=None, formatted="N/A", benchmark=f"設定基準 {target_pbr:.1f}倍以下", score=50, status="na", comment="データ取得不可"), 0))

    # 3. PEG Ratio or EV/EBITDA
    peg = _safe_float(info.get("trailingPegRatio")) or _safe_float(info.get("pegRatio"))
    ev_ebitda = _safe_float(info.get("enterpriseToEbitda"))
    if peg is not None and 0.05 <= peg <= 10.0:
        sc = _piecewise_score(peg, [(0.5, 96), (1.0, 82), (1.5, 64), (2.2, 42), (3.5, 18)])
        cmt = "成長率を考慮すると非常に割安" if peg <= 1.0 else ("成長見合いの妥当水準" if peg <= 1.7 else "成長期待先行でやや割高")
        if peg <= 1.0:
            highlights.append(f"PEGレシオ {peg:.2f}倍（成長加味で割安）")
        items.append((MetricItem(key="peg", label="PEGレシオ", value=round(peg, 2), formatted=f"{peg:.2f}倍", benchmark="割安目安 1.0倍以下", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 18))
    elif ev_ebitda is not None and 1.0 <= ev_ebitda <= 60.0:
        sc = _piecewise_score(ev_ebitda, [(5, 94), (8, 82), (12, 65), (18, 44), (28, 20)])
        cmt = "キャッシュ創出力に対し割安" if ev_ebitda <= 9 else ("標準レンジ" if ev_ebitda <= 15 else "EV/EBITDAは高め")
        items.append((MetricItem(key="ev_ebitda", label="EV/EBITDA倍率", value=round(ev_ebitda, 1), formatted=f"{ev_ebitda:.1f}倍", benchmark="割安目安 10倍以下", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 18))
    else:
        items.append((MetricItem(key="ev_ebitda", label="EV/EBITDA倍率", value=None, formatted="N/A", benchmark="割安目安 10倍以下", score=50, status="na", comment="金融業等で未算出"), 0))

    # 4. Dividend Yield
    div_pct = get_dividend_yield_pct(info, current_price)
    if div_pct is not None:
        ratio = div_pct / max(target_div, 1.0)
        sc = _piecewise_score(ratio, [(0.0, 32), (0.3, 46), (0.7, 64), (1.0, 80), (1.4, 94)])
        cmt = "魅力的な高配当利回り" if div_pct >= target_div else ("配当還元あり" if div_pct >= 1.5 else "無配・成長投資優先")
        if div_pct >= target_div:
            highlights.append(f"配当利回り {div_pct:.2f}% の魅力的なインカム")
        items.append((MetricItem(key="dividend_yield", label="配当利回り", value=div_pct, formatted=f"{div_pct:.2f}%", benchmark=f"設定目標 {target_div:.1f}%以上", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 16))
    else:
        items.append((MetricItem(key="dividend_yield", label="配当利回り", value=0.0, formatted="0.00%", benchmark=f"設定目標 {target_div:.1f}%以上", score=35.0, status="neutral", comment="無配または配当データなし"), 10))

    # 5. 52-Week Price Range Position (low position = better entry value)
    hi52 = tech.get("high_52w")
    lo52 = tech.get("low_52w")
    if hi52 and lo52 and hi52 > lo52:
        pos_pct = round(((current_price - lo52) / (hi52 - lo52)) * 100.0, 1)
        pos_pct = _clamp(pos_pct, 0.0, 100.0)
        # Lower in 52w range scores higher for valuation entry (with slight caution at extreme bottom)
        sc = _piecewise_score(pos_pct, [(0, 76), (25, 86), (50, 68), (75, 48), (92, 30), (100, 22)])
        cmt = "52週安値圏で押し目妙味" if pos_pct <= 35 else ("52週レンジ中盤" if pos_pct <= 70 else "52週高値圏（高値掴み注意）")
        if pos_pct >= 88:
            warnings.append(f"52週レンジ上位 {pos_pct:.0f}% の高値圏")
        items.append((MetricItem(key="range_52w", label="52週レンジ現在位置", value=pos_pct, formatted=f"下から {pos_pct:.0f}%", benchmark="押し目圏 40%以下", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 14))

    score = _weighted_pillar_score(items)
    grade, rating_5 = score_to_grade(score)
    summary = (
        "収益力・資産価値に対して株価は明確な割安圏にあり、エントリー妙味が高い状態です。" if score >= 78 else
        "株価指標は適正〜やや割安レンジに収まっており、過度な割高感はありません。" if score >= 62 else
        "概ね適正水準の株価評価です。押し目タイミングを見極めるとさらに有利です。" if score >= 48 else
        "人気・成長期待が強く織り込まれ割高感があります。目標買値までの調整待ちが無難です。"
    )
    return PillarScore(
        id="valuation",
        title="③ 株価指標（割安・割高）",
        subtitle="PER・PBR・PEG/EV/EBITDA・配当利回り・価格位置",
        score=score,
        grade=grade,
        rating_5=rating_5,
        weight_pct=weight_pct,
        summary=summary,
        metrics=[m for m, _ in items],
        highlights=highlights,
        warnings=warnings,
    )


def _build_disclosure_pillar(bundle: Dict[str, Any], settings: Dict[str, Any], weight_pct: float) -> PillarScore:
    """④ 開示・ニュース（変化・カタリスト）"""
    info = bundle["info"]
    tech = bundle["technical"]
    current_price = bundle["current_price"]
    news_raw = bundle.get("news_disclosures", [])
    news_items = [NewsDisclosureItem(**n) if isinstance(n, dict) else n for n in news_raw]

    items: List[Tuple[MetricItem, float]] = []
    highlights: List[str] = []
    warnings: List[str] = []

    # 1. News & Disclosure Sentiment Score
    pos_cnt = sum(1 for n in news_items if n.sentiment == "positive")
    neg_cnt = sum(1 for n in news_items if n.sentiment == "negative")
    disc_cnt = sum(1 for n in news_items if n.category in ("disclosure", "earnings", "dividend"))
    total_n = len(news_items)
    if total_n > 0:
        net_ratio = (pos_cnt - neg_cnt) / max(total_n, 3)
        sc = _clamp(58.0 + net_ratio * 70.0 + min(disc_cnt, 4) * 2.0, 15.0, 96.0)
        cmt = f"好材料優勢（好:{pos_cnt} / 懸念:{neg_cnt} / 開示決算:{disc_cnt}）" if pos_cnt > neg_cnt else (
            f"懸念材料やや多め（好:{pos_cnt} / 懸念:{neg_cnt}）" if neg_cnt > pos_cnt else
            f"中立的な報道トーン（全{total_n}件・開示決算:{disc_cnt}件）"
        )
        if pos_cnt >= 2 and pos_cnt > neg_cnt:
            highlights.append(f"直近ニュース・開示で好材料が優勢（好材料{pos_cnt}件）")
        if neg_cnt >= 2 and neg_cnt > pos_cnt:
            warnings.append(f"直近ニュースにネガティブ報道あり（懸念{neg_cnt}件）")
        items.append((MetricItem(key="news_sentiment", label="ニュース・開示センチメント", value=round(net_ratio * 100, 1), formatted=f"好{pos_cnt} / 中{total_n - pos_cnt - neg_cnt} / 懸念{neg_cnt}", benchmark="好材料優勢", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 32))
    else:
        items.append((MetricItem(key="news_sentiment", label="ニュース・開示センチメント", value=0.0, formatted="記事取得少", benchmark="最新開示チェック", score=52.0, status="neutral", comment="直近の主要ニュースが少なめ"), 20))

    # 2. Forward EPS Momentum (業績変化の兆し: 予想EPS vs 実績EPS)
    teps = _safe_float(info.get("trailingEps"))
    feps = _safe_float(info.get("forwardEps"))
    if teps is not None and feps is not None and teps > 0:
        eps_chg = round(((feps / teps) - 1.0) * 100.0, 1)
        sc = _piecewise_score(eps_chg, [(-25, 15), (-5, 38), (0, 54), (10, 74), (25, 90), (50, 98)])
        cmt = "今期〜来期の業績拡大変化が強い" if eps_chg >= 12 else ("緩やかな増益見通し" if eps_chg >= 2 else ("横ばい見通し" if eps_chg >= -5 else "減益予想の変化に注意"))
        if eps_chg >= 15:
            highlights.append(f"予想EPSが実績比 {eps_chg:+.1f}% と明確な増益変化")
        elif eps_chg <= -10:
            warnings.append(f"予想EPSが実績比 {eps_chg:.1f}% と減益見込み")
        items.append((MetricItem(key="eps_change", label="業績変化（予想vs実績EPS）", value=eps_chg, formatted=f"{eps_chg:+.1f}%", benchmark="増益変化 +5%以上", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 28))
    else:
        items.append((MetricItem(key="eps_change", label="業績変化（予想vs実績EPS）", value=None, formatted="N/A", benchmark="増益変化 +5%以上", score=50, status="na", comment="予想EPS未収録"), 0))

    # 3. Analyst Consensus Rating
    rec_mean = _safe_float(info.get("recommendationMean"))  # 1.0 Strong Buy -> 5.0 Sell
    rec_key = (info.get("recommendationKey") or "").lower()
    if rec_mean is not None and 1.0 <= rec_mean <= 5.0:
        sc = _piecewise_score(rec_mean, [(1.2, 95), (1.8, 84), (2.4, 70), (3.0, 52), (3.8, 30), (4.5, 15)])
        rec_jp = {"strong_buy": "強気買い", "buy": "買い", "hold": "中立", "underperform": "弱気", "sell": "売り"}.get(rec_key, f"評価 {rec_mean:.1f}")
        if rec_mean <= 2.0:
            highlights.append(f"アナリスト評価が「{rec_jp} ({rec_mean:.1f}/5)」と高評価")
        items.append((MetricItem(key="analyst_rating", label="アナリスト評価変化", value=round(rec_mean, 2), formatted=f"{rec_jp} ({rec_mean:.1f})", benchmark="1.0強気〜5.0弱気（2.2以下良）", score=round(sc, 1), status=score_to_status(sc), comment="市場の期待感・見直し買い動向"), 22))
    else:
        items.append((MetricItem(key="analyst_rating", label="アナリスト評価", value=None, formatted="カバー少", benchmark="参考指標", score=50, status="na", comment="アナリストカバレッジなし"), 0))

    # 4. Technical Trend Change (vs 200-day SMA)
    sma200 = tech.get("sma_200")
    sma50 = tech.get("sma_50")
    if sma200 and sma200 > 0:
        diff200 = round(((current_price / sma200) - 1.0) * 100.0, 1)
        golden = bool(sma50 and sma50 > sma200)
        sc = _piecewise_score(diff200, [(-25, 25), (-10, 44), (0, 62), (8, 78), (20, 84), (40, 68)])
        if golden:
            sc = _clamp(sc + 5)
        cmt = "上昇トレンド継続（ゴールデンクロス圏）" if (diff200 > 0 and golden) else ("200日線上を維持" if diff200 >= 0 else "200日線下（反転待ち局面）")
        items.append((MetricItem(key="trend_200d", label="トレンド変化（200日線乖離）", value=diff200, formatted=f"{diff200:+.1f}%", benchmark="上昇基調 0〜+15%", score=round(sc, 1), status=score_to_status(sc), comment=cmt), 18))

    score = _weighted_pillar_score(items)
    grade, rating_5 = score_to_grade(score)
    summary = (
        "好材料ニュース・増益変化・市場評価の追い風が揃い、株価カタリストが豊富です。" if score >= 76 else
        "開示・ニュース動向は概ねポジティブで、堅調な変化トレンドが見られます。" if score >= 62 else
        "足元のニュース・開示は中立的です。次回決算や株主還元発表などの変化に注目です。" if score >= 48 else
        "業績予想の下方変化やネガティブ報道が見られるため、悪材料出尽くしを慎重に見極めましょう。"
    )
    return PillarScore(
        id="disclosure",
        title="④ 開示・ニュース（変化）",
        subtitle="適時開示・ニュースセンチメント・業績変化・評価動向",
        score=score,
        grade=grade,
        rating_5=rating_5,
        weight_pct=weight_pct,
        summary=summary,
        metrics=[m for m, _ in items],
        highlights=highlights,
        warnings=warnings,
    )


def compute_report_card(bundle: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    """Compute full 4-pillar report card and teacher's overall summary."""
    raw_w = settings.get("weights", {"earnings": 30, "financial": 25, "valuation": 25, "disclosure": 20})
    w_sum = sum(max(0.0, float(raw_w.get(k, 25))) for k in ("earnings", "financial", "valuation", "disclosure")) or 100.0
    w_norm = {
        k: round((max(0.0, float(raw_w.get(k, 25))) / w_sum) * 100.0, 1)
        for k in ("earnings", "financial", "valuation", "disclosure")
    }

    p1 = _build_earnings_pillar(bundle, settings, w_norm["earnings"])
    p2 = _build_financial_pillar(bundle, settings, w_norm["financial"])
    p3 = _build_valuation_pillar(bundle, settings, w_norm["valuation"])
    p4 = _build_disclosure_pillar(bundle, settings, w_norm["disclosure"])
    pillars = [p1, p2, p3, p4]

    overall_score = round(
        (p1.score * w_norm["earnings"] + p2.score * w_norm["financial"] + p3.score * w_norm["valuation"] + p4.score * w_norm["disclosure"]) / 100.0,
        1,
    )
    overall_grade, overall_rating_5 = score_to_grade(overall_score)

    strengths: List[str] = []
    risks: List[str] = []
    for p in pillars:
        strengths.extend(p.highlights)
        risks.extend(p.warnings)
    if not strengths:
        best_p = max(pillars, key=lambda x: x.score)
        strengths.append(f"{best_p.title}が最も高評価（{best_p.score:.0f}点・{best_p.grade}判定）")
    if not risks:
        worst_p = min(pillars, key=lambda x: x.score)
        risks.append(f"4軸の中では{worst_p.title}（{worst_p.score:.0f}点）を重点モニタリング")

    best_p = max(pillars, key=lambda x: x.score)
    worst_p = min(pillars, key=lambda x: x.score)
    name = bundle["name"]
    if overall_grade == "S":
        teacher = f"{name}は総合{overall_score:.1f}点（S評価・評定5）の優等生銘柄です。特に{best_p.title}が抜きん出ており、主力候補として十分に検討できる内容です。"
    elif overall_grade == "A":
        teacher = f"{name}は総合{overall_score:.1f}点（A評価・評定4）の優良銘柄です。{best_p.title}の強みが光る一方、{worst_p.title}の水準を意識しながら買いタイミングを計るのが有効です。"
    elif overall_grade == "B":
        teacher = f"{name}は総合{overall_score:.1f}点（B評価・評定3）の標準〜堅実評価です。{best_p.title}は評価できるものの、{worst_p.title}に改善・押し目待ちの余地があるため、適正買値と周期性を併せて判断しましょう。"
    elif overall_grade == "C":
        teacher = f"{name}は総合{overall_score:.1f}点（C評価・評定2）で慎重姿勢が求められる成績です。{worst_p.title}の弱さが足を引っ張っているため、業績や株価指標の改善を確認してから検討するのが無難です。"
    else:
        teacher = f"{name}は総合{overall_score:.1f}点（D評価・評定1）と厳しい結果です。複数項目に懸念が見られるため、明確な業績底打ちや大幅な安全域が確保できるまで見送りを推奨します。"

    # Turnaround (変化点・黒字転換) & Shikiho Check-Order Quick Sheet
    turnaround_analysis, shikiho_sheet = compute_turnaround_and_shikiho(bundle, settings)
    recommended_preset = compute_recommended_preset(bundle, turnaround_analysis)

    # When user selects "turnaround" preset, blend turnaround_score into overall score
    if settings.get("preset") == "turnaround" and turnaround_analysis.get("score", 0) >= 35:
        t_score = float(turnaround_analysis["score"])
        overall_score = round(_clamp(overall_score * 0.78 + t_score * 0.22), 1)
        overall_grade, overall_rating_5 = score_to_grade(overall_score)
        teacher = (
            f"【変化点・ターンアラウンド評価】{teacher} "
            f"変化点スコアは {t_score:.0f}点（{turnaround_analysis.get('label', '')}）です。"
        )

    return {
        "overall_score": overall_score,
        "overall_grade": overall_grade,
        "overall_rating_5": overall_rating_5,
        "teacher_comment": teacher,
        "strengths": strengths[:5],
        "risks": risks[:5],
        "pillars": pillars,
        "turnaround_analysis": turnaround_analysis,
        "shikiho_sheet": shikiho_sheet,
        "recommended_preset": recommended_preset,
    }


_SHIKIHO_KEYWORDS: List[Tuple[str, str]] = [
    ("黒字転換", "turnaround"),
    ("黒字化", "turnaround"),
    ("黒字定着", "turnaround"),
    ("構造改革", "turnaround"),
    ("事業売却", "turnaround"),
    ("リストラ", "turnaround"),
    ("不採算", "turnaround"),
    ("上方修正", "catalyst"),
    ("増額", "catalyst"),
    ("最高益", "catalyst"),
    ("続伸", "catalyst"),
    ("上振れ", "catalyst"),
    ("過去最高", "catalyst"),
    ("増配", "catalyst"),
    ("自社株買い", "catalyst"),
    ("生成AI", "theme"),
    ("AI", "theme"),
    ("データセンター", "theme"),
    ("半導体", "theme"),
    ("turnaround", "turnaround"),
    ("restructuring", "turnaround"),
    ("profitability", "turnaround"),
    ("raises guidance", "catalyst"),
    ("record revenue", "catalyst"),
    ("record profit", "catalyst"),
    ("buyback", "catalyst"),
]


def compute_turnaround_and_shikiho(
    bundle: Dict[str, Any],
    settings: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Compute Proposal 1 (Turnaround / Change-Point Detection) & Proposal 2 (Shikiho Check-Order Sheet)."""
    info = bundle.get("info") or {}
    trends = bundle.get("annual_trends") or []
    news_items = bundle.get("news_disclosures") or []
    jq = bundle.get("jquants_enrichment") or {}
    currency = bundle.get("currency", "JPY")
    csym = bundle.get("currency_symbol", "¥")
    current_price = float(bundle.get("current_price") or 0.0)
    market_cap = _safe_float(info.get("marketCap"))

    # --- Extract latest & prior annual figures ---
    # annual_trends is sorted oldest -> newest
    rev_list = [(t.get("year"), _safe_float(t.get("revenue"))) for t in trends if _safe_float(t.get("revenue")) is not None]
    op_list = [(t.get("year"), _safe_float(t.get("operating_income"))) for t in trends if _safe_float(t.get("operating_income")) is not None]
    ni_list = [(t.get("year"), _safe_float(t.get("net_income"))) for t in trends if _safe_float(t.get("net_income")) is not None]
    ocf_list = [(t.get("year"), _safe_float(t.get("operating_cash_flow"))) for t in trends if _safe_float(t.get("operating_cash_flow")) is not None]
    eq_list = [
        (t.get("year"), _safe_float(t.get("stockholders_equity")), _safe_float(t.get("total_assets")))
        for t in trends
        if _safe_float(t.get("stockholders_equity")) is not None and _safe_float(t.get("total_assets"))
    ]

    prev_rev = rev_list[-2][1] if len(rev_list) >= 2 else None
    curr_rev = rev_list[-1][1] if len(rev_list) >= 1 else _safe_float(info.get("totalRevenue"))
    rev_yoy = round(((curr_rev - prev_rev) / abs(prev_rev)) * 100.0, 1) if (prev_rev and curr_rev is not None and abs(prev_rev) > 0) else (
        round(_safe_float(info.get("revenueGrowth")) * 100.0, 1) if _safe_float(info.get("revenueGrowth")) is not None else None
    )

    prev_op = op_list[-2][1] if len(op_list) >= 2 else None
    curr_op = op_list[-1][1] if len(op_list) >= 1 else None
    op_yoy = round(((curr_op - prev_op) / abs(prev_op)) * 100.0, 1) if (prev_op and curr_op is not None and abs(prev_op) > 0) else None

    # Optional J-Quants V2 forecast operating income
    jq_fop = _safe_float(jq.get("forecast_operating_profit"))

    prev_ni = ni_list[-2][1] if len(ni_list) >= 2 else None
    curr_ni = ni_list[-1][1] if len(ni_list) >= 1 else None
    ni_yoy = round(((curr_ni - prev_ni) / abs(prev_ni)) * 100.0, 1) if (prev_ni and curr_ni is not None and abs(prev_ni) > 0) else None

    trailing_eps = _safe_float(info.get("trailingEps"))
    forward_eps = _safe_float(info.get("forwardEps"))
    eps_growth_pct: Optional[float] = None
    if trailing_eps is not None and forward_eps is not None and abs(trailing_eps) > 0.01:
        eps_growth_pct = round(((forward_eps - trailing_eps) / abs(trailing_eps)) * 100.0, 1)
    elif _safe_float(info.get("earningsGrowth")) is not None:
        eps_growth_pct = round(float(info["earningsGrowth"]) * 100.0, 1)

    roe_raw = _safe_float(info.get("returnOnEquity"))
    roe_pct = round(roe_raw * 100.0, 1) if roe_raw is not None else None
    if roe_pct is None and curr_ni is not None and eq_list and eq_list[-1][1] and eq_list[-1][1] > 0:
        roe_pct = round((curr_ni / eq_list[-1][1]) * 100.0, 1)

    equity_ratio_pct: Optional[float] = None
    if eq_list and eq_list[-1][2] and eq_list[-1][2] > 0:
        equity_ratio_pct = round((eq_list[-1][1] / eq_list[-1][2]) * 100.0, 1)

    ocf_latest = ocf_list[-1][1] if ocf_list else _safe_float(info.get("operatingCashflow"))

    # --- Keyword scan across news & company summary ---
    corpus = " ".join(
        [str(n.get("title") or "") for n in news_items[:15]]
        + [str(info.get("longBusinessSummary") or "")[:600]]
    )
    corpus_lower = corpus.lower()
    matched_kw: List[Dict[str, str]] = []
    seen_kw = set()
    for kw, cat in _SHIKIHO_KEYWORDS:
        if kw.lower() in corpus_lower and kw not in seen_kw:
            seen_kw.add(kw)
            matched_kw.append({"word": kw, "category": cat})

    # ================= PROPOSAL 1: Turnaround / Change-Point Analysis =================
    t_score = 0.0
    signals: List[Dict[str, str]] = []
    has_core_recovery = False

    # 1. Operating income turnaround (赤字 → 黒字)
    if prev_op is not None and curr_op is not None:
        if prev_op < 0 and curr_op > 0:
            t_score += 32
            has_core_recovery = True
            signals.append({
                "tag": "営業黒字転換",
                "impact": "high",
                "title": "本業（営業利益）が赤字から黒字へ転換",
                "detail": f"前期 {_format_large_currency(prev_op, currency, csym)} → 直近 {_format_large_currency(curr_op, currency, csym)} と収益構造が好転しています。",
            })
        elif prev_op < 0 and curr_op < 0 and abs(curr_op) <= abs(prev_op) * 0.65:
            shrink = round((1.0 - abs(curr_op) / abs(prev_op)) * 100.0, 1)
            t_score += 18
            has_core_recovery = True
            signals.append({
                "tag": "営業赤字大幅縮小",
                "impact": "medium",
                "title": f"営業赤字が前年比 {shrink:.0f}% 縮小",
                "detail": f"前期 {_format_large_currency(prev_op, currency, csym)} → 直近 {_format_large_currency(curr_op, currency, csym)}。黒字定着への転換点に注目。",
            })
        elif prev_op > 0 and curr_op > prev_op * 1.45:
            t_score += 20
            has_core_recovery = True
            signals.append({
                "tag": "営業益急拡大",
                "impact": "high",
                "title": f"営業利益が前年比 +{op_yoy:.1f}% と急伸",
                "detail": f"前期 {_format_large_currency(prev_op, currency, csym)} → 直近 {_format_large_currency(curr_op, currency, csym)}。",
            })
        elif prev_op > 0 and curr_op > prev_op * 1.18:
            t_score += 10
            signals.append({
                "tag": "営業増益基調",
                "impact": "low",
                "title": f"営業利益が前年比 +{op_yoy:.1f}% と堅調に伸長",
                "detail": f"前期 {_format_large_currency(prev_op, currency, csym)} → 直近 {_format_large_currency(curr_op, currency, csym)}。",
            })

    # 1b. J-Quants forecast operating profit turnaround
    if jq_fop is not None and curr_op is not None and curr_op < 0 and jq_fop > 0:
        t_score += 24
        has_core_recovery = True
        signals.append({
            "tag": "会社予想・黒字転換",
            "impact": "high",
            "title": "J-Quants公式 会社予想で営業黒字転換見込み",
            "detail": f"実績 {_format_large_currency(curr_op, currency, csym)} → 会社予想 {_format_large_currency(jq_fop, currency, csym)}。",
        })

    # 2. Net income turnaround
    if prev_ni is not None and curr_ni is not None:
        if prev_ni < 0 and curr_ni > 0:
            t_score += 22
            has_core_recovery = True
            signals.append({
                "tag": "最終黒字転換",
                "impact": "high",
                "title": "最終損益（純利益）が黒字転換",
                "detail": f"前期 {_format_large_currency(prev_ni, currency, csym)} → 直近 {_format_large_currency(curr_ni, currency, csym)}。",
            })
        elif prev_ni < 0 and curr_ni < 0 and abs(curr_ni) <= abs(prev_ni) * 0.55:
            shrink = round((1.0 - abs(curr_ni) / abs(prev_ni)) * 100.0, 1)
            t_score += 14
            has_core_recovery = True
            signals.append({
                "tag": "最終赤字縮小",
                "impact": "medium",
                "title": f"最終赤字が前年比 {shrink:.0f}% 縮小",
                "detail": "悪材料出尽くし・構造改革の進展兆候として注視できます。",
            })

    # 3. EPS turnaround or sharp jump
    if trailing_eps is not None and forward_eps is not None:
        if trailing_eps <= 0 and forward_eps > 0:
            t_score += 28
            has_core_recovery = True
            signals.append({
                "tag": "EPS黒字転換予想",
                "impact": "high",
                "title": "一株利益（EPS）が今期プラス転換見込み",
                "detail": f"実績EPS {csym}{trailing_eps:,.1f} → 予想EPS {csym}{forward_eps:,.1f}。株価見直し買いの強い起爆剤になりやすい局面です。",
            })
        elif trailing_eps > 0 and eps_growth_pct is not None and eps_growth_pct >= 30:
            t_score += 18
            has_core_recovery = True
            signals.append({
                "tag": "EPS急伸予想",
                "impact": "high",
                "title": f"予想EPSが実績比 +{eps_growth_pct:.1f}% と大幅伸長",
                "detail": f"実績EPS {csym}{trailing_eps:,.1f} → 予想EPS {csym}{forward_eps:,.1f}（PER拡大・株価跳ね上げ要因）。",
            })
        elif trailing_eps > 0 and eps_growth_pct is not None and eps_growth_pct >= 12:
            t_score += 8
            signals.append({
                "tag": "EPS増益予想",
                "impact": "low",
                "title": f"予想EPSが実績比 +{eps_growth_pct:.1f}% 増益見込み",
                "detail": f"実績EPS {csym}{trailing_eps:,.1f} → 予想EPS {csym}{forward_eps:,.1f}。",
            })

    # 4. Small-cap / low-price multiplier (ユニチカ型：小型×低位×変化点)
    is_small_cap = False
    if market_cap is not None:
        if currency == "JPY" and market_cap < 500e8:  # < 500億円
            is_small_cap = True
        elif currency != "JPY" and market_cap < 1.5e9:
            is_small_cap = True
    if is_small_cap and has_core_recovery:
        t_score += 14
        signals.append({
            "tag": "小型変化株",
            "impact": "medium",
            "title": "時価総額が小型で変化時の上値余地が大きい",
            "detail": f"時価総額 {_format_large_currency(market_cap, currency, csym)}。業績好転が株価に織り込まれると急騰しやすいサイズです。",
        })
    if currency == "JPY" and 0 < current_price <= 600 and has_core_recovery:
        t_score += 8
        signals.append({
            "tag": "低位株初動",
            "impact": "medium",
            "title": f"株価 {csym}{current_price:,.0f} の低位圏×業績回復",
            "detail": "悪材料が織り込まれやすい低位水準での好転は資金が集まりやすい傾向があります。",
        })

    # 5. Catalyst / restructuring keywords
    turnaround_kws = [k["word"] for k in matched_kw if k["category"] == "turnaround"]
    catalyst_kws = [k["word"] for k in matched_kw if k["category"] in ("catalyst", "theme")]
    if turnaround_kws:
        t_score += min(16, 8 + len(turnaround_kws) * 4)
        signals.append({
            "tag": "構造改革ワード",
            "impact": "medium",
            "title": f"ニュース・開示に変化点ワードを検知（{', '.join(turnaround_kws[:4])}）",
            "detail": "リストラ・事業売却・黒字化などの企業体質変化の動きが見られます。",
        })
    elif catalyst_kws:
        t_score += min(10, 4 + len(catalyst_kws) * 2)
        signals.append({
            "tag": "前向きキーワード",
            "impact": "low",
            "title": f"注目テーマ・好材料ワードを検知（{', '.join(catalyst_kws[:4])}）",
            "detail": "直近ニュース・事業概要に前向きなカタリストが含まれています。",
        })

    t_score = round(_clamp(t_score), 1)
    if t_score >= 58:
        t_level = "strong"
        t_label = "🔥 強い変化点・ターンアラウンド候補"
        t_headline = "「悪いものが良くなる」典型的な変化点シグナルが複数点灯しています。"
    elif t_score >= 32:
        t_level = "moderate"
        t_label = "⚡ 業績回復・変化シグナルあり"
        t_headline = "利益回復やEPS伸長、前向きカタリストの変化兆候が見られます。"
    elif t_score >= 15:
        t_level = "watch"
        t_label = "👀 一部変化の兆し"
        t_headline = "大きな転換点には至っていませんが、一部に改善・成長の動きがあります。"
    else:
        t_level = "none"
        t_label = "— 通常推移（変化点シグナルなし）"
        t_headline = "現時点で顕著な黒字転換・急回復シグナルは検出されていません。"

    turnaround_analysis = {
        "score": t_score,
        "level": t_level,
        "label": t_label,
        "headline": t_headline,
        "signals": signals[:6],
        "matched_keywords": matched_kw[:8],
    }

    # ================= PROPOSAL 2: Shikiho Check-Order Quick Sheet =================
    # Size classification
    if market_cap is None:
        size_label = "不明"
    elif currency == "JPY":
        size_label = (
            "超小型（〜300億）" if market_cap < 300e8 else
            "小型（300〜1,000億）" if market_cap < 1000e8 else
            "中型（1,000〜5,000億）" if market_cap < 5000e8 else
            "大型（5,000億〜）"
        )
    else:
        size_label = (
            "小型（<$2B）" if market_cap < 2e9 else
            "中型（$2B〜$10B）" if market_cap < 10e9 else
            "大型（$10B〜）"
        )

    rev_ok = rev_yoy is not None and rev_yoy > 0
    op_ok = (prev_op is not None and curr_op is not None and ((prev_op < 0 and curr_op > 0) or curr_op > prev_op)) or (
        jq_fop is not None and curr_op is not None and jq_fop > curr_op
    )
    eps_ok = (trailing_eps is not None and forward_eps is not None and forward_eps > trailing_eps) or (
        eps_growth_pct is not None and eps_growth_pct > 0
    )
    ocf_ok = ocf_latest is not None and ocf_latest > 0
    roe_ok = roe_pct is not None and roe_pct >= 10.0

    checks = [
        {"id": "revenue", "label": "売上高（利益の源泉）が伸長", "passed": rev_ok, "value": f"{rev_yoy:+.1f}%" if rev_yoy is not None else "—"},
        {"id": "op_income", "label": "営業利益が伸長／黒字転換", "passed": op_ok, "value": (f"{op_yoy:+.1f}%" if op_yoy is not None else ("黒字転換" if (prev_op and prev_op < 0 and curr_op and curr_op > 0) else "—"))},
        {"id": "eps", "label": "一株利益（EPS）が伸長予想", "passed": eps_ok, "value": f"{eps_growth_pct:+.1f}%" if eps_growth_pct is not None else "—"},
        {"id": "ocf", "label": "営業キャッシュフローが黒字", "passed": ocf_ok, "value": _format_large_currency(ocf_latest, currency, csym)},
        {"id": "roe", "label": "ROE 10%以上（稼ぐ効率）", "passed": roe_ok, "value": f"{roe_pct:.1f}%" if roe_pct is not None else "—"},
    ]
    passed_count = sum(1 for c in checks if c["passed"])

    shikiho_sheet = {
        "step1_keywords": [k["word"] for k in matched_kw[:6]],
        "step1_headline": news_items[0].get("title") if news_items else "直近ニュース未取得",
        "step2_market_cap": _format_large_currency(market_cap, currency, csym),
        "step2_size_label": size_label,
        "step2_equity_ratio_pct": equity_ratio_pct,
        "step3_roe_pct": roe_pct,
        "step3_ocf": _format_large_currency(ocf_latest, currency, csym),
        "step3_ocf_positive": ocf_ok,
        "step4_table": [
            {
                "label": "売上高（最重要）",
                "prev": _format_large_currency(prev_rev, currency, csym),
                "curr": _format_large_currency(curr_rev, currency, csym),
                "change": f"{rev_yoy:+.1f}%" if rev_yoy is not None else "—",
                "positive": rev_ok,
            },
            {
                "label": "営業利益",
                "prev": _format_large_currency(prev_op, currency, csym),
                "curr": _format_large_currency(curr_op, currency, csym),
                "change": (
                    "黒字転換" if (prev_op is not None and prev_op < 0 and curr_op is not None and curr_op > 0)
                    else (f"{op_yoy:+.1f}%" if op_yoy is not None else "—")
                ),
                "positive": op_ok,
            },
            {
                "label": "純利益",
                "prev": _format_large_currency(prev_ni, currency, csym),
                "curr": _format_large_currency(curr_ni, currency, csym),
                "change": (
                    "黒字転換" if (prev_ni is not None and prev_ni < 0 and curr_ni is not None and curr_ni > 0)
                    else (f"{ni_yoy:+.1f}%" if ni_yoy is not None else "—")
                ),
                "positive": (ni_yoy is not None and ni_yoy > 0) or (prev_ni is not None and prev_ni < 0 and curr_ni is not None and curr_ni > 0),
            },
            {
                "label": "一株利益（EPS）",
                "prev": f"{csym}{trailing_eps:,.1f}" if trailing_eps is not None else "—",
                "curr": f"{csym}{forward_eps:,.1f} (予)" if forward_eps is not None else "—",
                "change": (
                    "黒字転換" if (trailing_eps is not None and trailing_eps <= 0 and forward_eps is not None and forward_eps > 0)
                    else (f"{eps_growth_pct:+.1f}%" if eps_growth_pct is not None else "—")
                ),
                "positive": eps_ok,
            },
        ],
        "checks": checks,
        "passed_count": passed_count,
        "total_checks": len(checks),
    }

    return turnaround_analysis, shikiho_sheet



def compute_recommended_preset(
    bundle: Dict[str, Any],
    turnaround_analysis: Dict[str, Any],
) -> Dict[str, Any]:
    """Recommend the most fitting evaluation style preset for a specific company's stage & characteristics."""
    info = bundle.get("info") or {}
    market_label = str(bundle.get("market_label") or "")
    current_price = float(bundle.get("current_price") or 0.0)
    t_score = float((turnaround_analysis or {}).get("score") or 0.0)

    div_yield = get_dividend_yield_pct(info, current_price)
    pbr = _safe_float(info.get("priceToBook"))
    per = _safe_float(info.get("forwardPE")) or _safe_float(info.get("trailingPE"))
    rev_g = _safe_float(info.get("revenueGrowth"))
    rev_g_pct = rev_g * 100.0 if rev_g is not None else None
    roe = _safe_float(info.get("returnOnEquity"))
    roe_pct = roe * 100.0 if roe is not None else None
    trailing_eps = _safe_float(info.get("trailingEps"))
    forward_eps = _safe_float(info.get("forwardEps"))
    eps_g_pct = (
        ((forward_eps - trailing_eps) / abs(trailing_eps)) * 100.0
        if (trailing_eps is not None and forward_eps is not None and abs(trailing_eps) > 0.01)
        else None
    )

    # 1. Turnaround / Change-point stock (黒字転換・急回復)
    if t_score >= 45:
        return {
            "id": "turnaround",
            "name": "変化点・ターンアラウンド（四季報プロ流）",
            "short_name": "変化点・ターンアラウンド",
            "reason": f"変化点スコアが{t_score:.0f}点と高く（黒字転換・業績急回復・構造改革など）、現在の財務水準より『業績の改善幅・変化』を重視する見方が適しています。",
            "company_type": "変化点・回復局面型",
        }

    # 2. High-dividend / income stock
    if div_yield is not None and div_yield >= 3.5 and (rev_g_pct is None or rev_g_pct < 15):
        return {
            "id": "dividend",
            "name": "高配当・インカム重視",
            "short_name": "高配当重視",
            "reason": f"配当利回りが {div_yield:.2f}% と高水準のため、成長率よりも『配当の持続性・財務の安全性・割安度』を重視する見方が適しています。",
            "company_type": "高配当・成熟インカム型",
        }

    # 3. High-growth / TSE Growth stock
    is_growth_seg = "グロース" in market_label
    if (
        is_growth_seg
        or (rev_g_pct is not None and rev_g_pct >= 15.0)
        or (eps_g_pct is not None and eps_g_pct >= 22.0)
        or (roe_pct is not None and roe_pct >= 20.0 and (pbr is None or pbr >= 2.5))
    ):
        reasons = []
        if is_growth_seg:
            reasons.append("東証グロース上場")
        if rev_g_pct is not None and rev_g_pct >= 15.0:
            reasons.append(f"売上成長率 +{rev_g_pct:.1f}%")
        if eps_g_pct is not None and eps_g_pct >= 22.0:
            reasons.append(f"EPS成長予想 +{eps_g_pct:.1f}%")
        if roe_pct is not None and roe_pct >= 20.0:
            reasons.append(f"高ROE {roe_pct:.1f}%")
        return {
            "id": "growth",
            "name": "グロース成長重視",
            "short_name": "グロース重視",
            "reason": f"{'・'.join(reasons[:2])}の成長企業のため、低PBR・配当よりも『売上・EPSの伸びと稼ぐ効率』を重視する見方が適しています。",
            "company_type": "高成長・グロース型",
        }

    # 4. Deep value / low-PBR mature stock
    if (pbr is not None and 0 < pbr <= 1.2) and (per is None or (0 < per <= 14.5)):
        return {
            "id": "value",
            "name": "バリュー割安重視",
            "short_name": "バリュー重視",
            "reason": f"PBR {pbr:.2f}倍{f'・PER {per:.1f}倍' if per else ''}と指標面が割安圏にあるため、資産価値と安全域を重視するバリュー視点が適しています。",
            "company_type": "割安・バリュー型",
        }

    # 5. Balanced default
    return {
        "id": "balanced",
        "name": "バランス型（標準）",
        "short_name": "バランス型",
        "reason": "業績・財務・指標・変化の偏りが少ない総合型の企業のため、4軸を均等に評価するバランス型が標準的な見方として適しています。",
        "company_type": "総合・バランス型",
    }
