"""3-Year Monthly Seasonality & Cycle Pattern Engine:
Detects stocks where at least 2 of the past 3 years share a similar monthly up/down cycle,
and predicts the optimal buying month(s) and profit-taking month(s).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .models import MonthlyStat, SeasonalityAnalysis, YearPairSimilarity


def _pearson_corr(xs: List[float], ys: List[float]) -> Optional[float]:
    if len(xs) < 6 or len(ys) < 6:
        return None
    a = np.array(xs, dtype=float)
    b = np.array(ys, dtype=float)
    if np.std(a) < 1e-9 or np.std(b) < 1e-9:
        return 0.0
    c = float(np.corrcoef(a, b)[0, 1])
    if np.isnan(c) or np.isinf(c):
        return None
    return round(c, 3)


def _detrend_year_levels(month_to_close: Dict[int, float]) -> Dict[int, float]:
    """Compute within-year detrended relative price index (mean=100) to isolate pure seasonal ups/downs."""
    months = sorted(month_to_close.keys())
    if len(months) < 4:
        return {}
    x = np.array(months, dtype=float)
    y = np.array([month_to_close[m] for m in months], dtype=float)
    mean_y = float(np.mean(y))
    if mean_y <= 0:
        return {}
    # Normalize around 100
    norm = (y / mean_y) * 100.0
    # Remove linear intra-year drift so a pure straight-line uptrend doesn't fake a seasonal cycle
    slope, intercept = np.polyfit(x, norm, 1)
    trend = slope * x + intercept
    detrended = 100.0 + (norm - trend)
    return {int(m): round(float(val), 2) for m, val in zip(months, detrended)}


def compute_seasonality(
    monthly_series: List[Dict[str, Any]],
    settings: Dict[str, Any],
) -> SeasonalityAnalysis:
    """Analyze 3-year monthly price movements and predict buy month if >=2 years move similarly."""
    rules = settings.get("seasonality_rules", {})
    corr_threshold = float(rules.get("correlation_threshold", 0.45))
    dir_threshold = float(rules.get("direction_match_threshold", 66.7))
    mode = str(rules.get("mode", "hybrid")).lower()

    thresholds_used = {
        "correlation_threshold": corr_threshold,
        "direction_match_threshold": dir_threshold,
        "mode": mode,
    }

    # Deduplicate to one close per (year, month) in chronological order
    ym_close: Dict[Tuple[int, int], float] = {}
    for pt in monthly_series:
        yr = int(pt["year"])
        mo = int(pt["month"])
        c = float(pt["close"])
        if c > 0:
            ym_close[(yr, mo)] = c

    sorted_keys = sorted(ym_close.keys())
    if len(sorted_keys) < 20:
        return SeasonalityAnalysis(
            has_sufficient_data=False,
            has_2yr_pattern=False,
            pattern_strength="none",
            pattern_label="データ不足（上場期間が短い等）",
            prediction_headline="過去3年分の月次データが不足しているため周期性判定をスキップしました",
            prediction_detail="周期性予測には最低2年以上（推奨3年以上）の月次株価履歴が必要です。",
            thresholds_used=thresholds_used,
        )

    # Calculate month-over-month returns for every (year, month)
    returns_by_year: Dict[int, Dict[int, float]] = {}
    closes_by_year: Dict[int, Dict[int, float]] = {}
    for i, (yr, mo) in enumerate(sorted_keys):
        closes_by_year.setdefault(yr, {})[mo] = ym_close[(yr, mo)]
        if i > 0:
            prev_close = ym_close[sorted_keys[i - 1]]
            if prev_close > 0:
                ret = ((ym_close[(yr, mo)] / prev_close) - 1.0) * 100.0
                returns_by_year.setdefault(yr, {})[mo] = round(ret, 2)

    # Pick the 3 most recent years that each have at least 8 months of return data
    candidate_years = [yr for yr in sorted(returns_by_year.keys()) if len(returns_by_year[yr]) >= 8]
    if len(candidate_years) < 2:
        return SeasonalityAnalysis(
            has_sufficient_data=False,
            has_2yr_pattern=False,
            pattern_strength="none",
            pattern_label="データ不足",
            prediction_headline="比較可能な年次サイクルが2年分未満のため周期性判定をスキップしました",
            prediction_detail="少なくとも2年分以上の月次騰落データが必要です。",
            thresholds_used=thresholds_used,
        )

    analyzed_years = candidate_years[-3:]  # Past 3 years

    # Compute within-year detrended seasonal levels for each analyzed year
    levels_by_year: Dict[int, Dict[int, float]] = {
        yr: _detrend_year_levels(closes_by_year.get(yr, {})) for yr in analyzed_years
    }

    # Evaluate every pair among the past 3 years
    all_pairs: List[YearPairSimilarity] = []
    for i in range(len(analyzed_years)):
        for j in range(i + 1, len(analyzed_years)):
            ya, yb = analyzed_years[i], analyzed_years[j]
            ra_map = returns_by_year.get(ya, {})
            rb_map = returns_by_year.get(yb, {})
            la_map = levels_by_year.get(ya, {})
            lb_map = levels_by_year.get(yb, {})

            common_r_months = sorted(set(ra_map.keys()) & set(rb_map.keys()))
            common_l_months = sorted(set(la_map.keys()) & set(lb_map.keys()))

            r_corr = _pearson_corr([ra_map[m] for m in common_r_months], [rb_map[m] for m in common_r_months])
            l_corr = _pearson_corr([la_map[m] for m in common_l_months], [lb_map[m] for m in common_l_months])

            matched_dir = 0
            for m in common_r_months:
                va, vb = ra_map[m], rb_map[m]
                if (va >= 0 and vb >= 0) or (va < 0 and vb < 0):
                    matched_dir += 1
            dir_pct = round((matched_dir / len(common_r_months)) * 100.0, 1) if common_r_months else None

            if mode == "return":
                comb = r_corr
            elif mode == "level":
                comb = l_corr
            else:
                if r_corr is not None and l_corr is not None:
                    comb = round(0.60 * r_corr + 0.40 * l_corr, 3)
                else:
                    comb = r_corr if r_corr is not None else l_corr

            is_sim = False
            if comb is not None and len(common_r_months) >= 8:
                if comb >= corr_threshold:
                    is_sim = True
                elif dir_pct is not None and dir_pct >= dir_threshold and comb >= (corr_threshold - 0.14):
                    is_sim = True

            all_pairs.append(
                YearPairSimilarity(
                    year_a=ya,
                    year_b=yb,
                    return_corr=r_corr,
                    level_corr=l_corr,
                    combined_corr=comb,
                    direction_match_pct=dir_pct,
                    matched_months=matched_dir,
                    compared_months=len(common_r_months),
                    is_similar=is_sim,
                )
            )

    all_pairs.sort(
        key=lambda p: (
            1 if p.is_similar else 0,
            p.combined_corr if p.combined_corr is not None else -2.0,
            p.direction_match_pct if p.direction_match_pct is not None else 0.0,
        ),
        reverse=True,
    )
    best_pair = all_pairs[0] if all_pairs else None
    similar_pair_count = sum(1 for p in all_pairs if p.is_similar)
    has_2yr_pattern = bool(best_pair and best_pair.is_similar)

    if has_2yr_pattern and best_pair:
        if similar_pair_count >= 2 or (best_pair.combined_corr is not None and best_pair.combined_corr >= corr_threshold + 0.16):
            pattern_strength = "strong"
            pattern_label = "強い月次周期を検出"
        else:
            pattern_strength = "moderate"
            pattern_label = "2年間で類似周期を検出"
    elif best_pair and best_pair.combined_corr is not None and best_pair.combined_corr >= 0.22:
        pattern_strength = "weak"
        pattern_label = "弱い季節性傾向（参考）"
    else:
        pattern_strength = "none"
        pattern_label = "明確な月次周期なし"

    # Focus years: matched 2-year pair gets higher weight (70%), remaining year gets 30%
    matched_years = {best_pair.year_a, best_pair.year_b} if best_pair else set(analyzed_years)

    # First pass: collect per-month return & level stats across analyzed years
    raw_avg_ret: Dict[int, Optional[float]] = {}
    raw_matched_ret: Dict[int, Optional[float]] = {}
    raw_avg_level: Dict[int, Optional[float]] = {}
    raw_win_rate: Dict[int, Optional[float]] = {}
    yearly_ret_map: Dict[int, Dict[str, Optional[float]]] = {}
    yearly_lvl_map: Dict[int, Dict[str, Optional[float]]] = {}

    for m in range(1, 13):
        rets_all: List[float] = []
        rets_matched: List[float] = []
        lvls_weighted: List[Tuple[float, float]] = []
        yr_r: Dict[str, Optional[float]] = {}
        yr_l: Dict[str, Optional[float]] = {}

        for yr in analyzed_years:
            rv = returns_by_year.get(yr, {}).get(m)
            lv = levels_by_year.get(yr, {}).get(m)
            yr_r[str(yr)] = rv
            yr_l[str(yr)] = lv
            if rv is not None:
                rets_all.append(rv)
                if yr in matched_years:
                    rets_matched.append(rv)
            if lv is not None:
                w = 0.70 if yr in matched_years else 0.30
                lvls_weighted.append((lv, w))

        yearly_ret_map[m] = yr_r
        yearly_lvl_map[m] = yr_l
        raw_avg_ret[m] = round(float(np.mean(rets_all)), 2) if rets_all else None
        raw_matched_ret[m] = round(float(np.mean(rets_matched)), 2) if rets_matched else raw_avg_ret[m]
        raw_win_rate[m] = round((sum(1 for v in rets_all if v > 0) / len(rets_all)) * 100.0, 0) if rets_all else None
        if lvls_weighted:
            w_tot = sum(w for _, w in lvls_weighted)
            raw_avg_level[m] = round(sum(v * w for v, w in lvls_weighted) / w_tot, 2)
        else:
            raw_avg_level[m] = None

    # Second pass: compute forward 2-month rally & buy/sell attractiveness score for each month
    monthly_stats: List[MonthlyStat] = []
    for m in range(1, 13):
        m_next1 = (m % 12) + 1
        m_next2 = ((m + 1) % 12) + 1
        r1 = raw_matched_ret.get(m_next1)
        r2 = raw_matched_ret.get(m_next2)
        fwd_2m: Optional[float] = None
        if r1 is not None and r2 is not None:
            fwd_2m = round(((1.0 + r1 / 100.0) * (1.0 + r2 / 100.0) - 1.0) * 100.0, 2)
        elif r1 is not None:
            fwd_2m = r1

        lvl = raw_avg_level.get(m)
        trough_bonus = (100.0 - lvl) * 1.4 if lvl is not None else 0.0
        peak_bonus = (lvl - 100.0) * 1.4 if lvl is not None else 0.0
        fwd_bonus = (fwd_2m or 0.0) * 1.15
        cur_dip_bonus = max(0.0, -(raw_matched_ret.get(m) or 0.0)) * 0.45

        # Consistency bonus: did both matched years rally in next 1-2 months or dip in month m?
        consistency = 0.0
        if best_pair:
            ya, yb = best_pair.year_a, best_pair.year_b
            ra_next = returns_by_year.get(ya, {}).get(m_next1)
            rb_next = returns_by_year.get(yb, {}).get(m_next1)
            if ra_next is not None and rb_next is not None and ra_next > 0 and rb_next > 0:
                consistency += 3.0
            la = levels_by_year.get(ya, {}).get(m)
            lb = levels_by_year.get(yb, {}).get(m)
            if la is not None and lb is not None and la < 99.5 and lb < 99.5:
                consistency += 2.5

        buy_score = round(trough_bonus + fwd_bonus + cur_dip_bonus + consistency, 2)
        sell_score = round(peak_bonus - fwd_bonus, 2)

        monthly_stats.append(
            MonthlyStat(
                month=m,
                label=f"{m}月",
                avg_return_pct=raw_avg_ret[m],
                matched_pair_avg_return_pct=raw_matched_ret[m],
                win_rate_pct=raw_win_rate[m],
                avg_relative_level=lvl,
                forward_2m_return_pct=fwd_2m,
                buy_score=buy_score,
                sell_score=sell_score,
                yearly_returns=yearly_ret_map[m],
                yearly_levels=yearly_lvl_map[m],
            )
        )

    ranked_buy = sorted(monthly_stats, key=lambda x: x.buy_score, reverse=True)
    ranked_sell = sorted(monthly_stats, key=lambda x: x.sell_score, reverse=True)

    primary_buy_month: Optional[int] = None
    primary_sell_month: Optional[int] = None
    rec_buy_months: List[int] = []
    rec_sell_months: List[int] = []
    months_until_next_buy: Optional[int] = None
    is_currently_buy_season = False
    current_month = datetime.now().month

    if has_2yr_pattern and best_pair:
        # Select top 2 non-identical buy months (prefer distinct windows if possible)
        primary_buy_month = ranked_buy[0].month
        rec_buy_months.append(primary_buy_month)
        for cand in ranked_buy[1:]:
            if cand.buy_score > 1.0:
                rec_buy_months.append(cand.month)
                break
        primary_sell_month = ranked_sell[0].month
        rec_sell_months.append(primary_sell_month)
        for cand in ranked_sell[1:]:
            if cand.month != primary_buy_month and cand.sell_score > 1.0:
                rec_sell_months.append(cand.month)
                break

        # Distance in months to next recommended buy month
        dists = [((bm - current_month) % 12) for bm in rec_buy_months]
        months_until_next_buy = min(dists) if dists else None
        is_currently_buy_season = current_month in rec_buy_months

        top_stat = ranked_buy[0]
        fwd_txt = f"{top_stat.forward_2m_return_pct:+.1f}%" if top_stat.forward_2m_return_pct is not None else "上昇傾向"
        alt_txt = f"（第2候補：{rec_buy_months[1]}月）" if len(rec_buy_months) > 1 else ""
        timing_txt = (
            "現在まさに買い時シーズンです！" if is_currently_buy_season else
            f"次の買い時（{primary_buy_month}月）まであと約 {months_until_next_buy}ヶ月です。"
        )
        prediction_headline = f"周期性あり！買い時予測は「{primary_buy_month}月」{alt_txt}"
        prediction_detail = (
            f"過去3年（{', '.join(str(y) for y in analyzed_years)}年）のうち、"
            f"{best_pair.year_a}年と{best_pair.year_b}年の月次推移が類似"
            f"（統合相関 r={best_pair.combined_corr:.2f}、方向一致 {best_pair.matched_months}/{best_pair.compared_months}ヶ月＝{best_pair.direction_match_pct:.0f}%）。"
            f"類似2年では{primary_buy_month}月頃に底打ちし、その後2ヶ月で平均 {fwd_txt} の反発傾向が見られます。"
            f"利確・高値目安は{primary_sell_month}月頃。{timing_txt}"
        )
    else:
        pair_txt = ""
        if best_pair and best_pair.combined_corr is not None:
            pair_txt = (
                f"最も近いペアは {best_pair.year_a}年×{best_pair.year_b}年"
                f"（統合相関 r={best_pair.combined_corr:.2f}、方向一致 {best_pair.direction_match_pct or 0:.0f}%）ですが、"
                f"設定しきい値（r≧{corr_threshold:.2f} または一致率≧{dir_threshold:.0f}%）を下回りました。"
            )
        ref_month = ranked_buy[0].month
        prediction_headline = "過去3年で2年間の明確な月次周期一致は未検出（季節性より業績・割安度重視）"
        prediction_detail = (
            f"{pair_txt} 月ごとの明確なサイクル銘柄ではないため、カレンダー時期にこだわらず"
            f"適正買値・決算変化を軸に判断するのが有効です。（参考：3年統計上の押し目傾向は{ref_month}月）"
        )

    return SeasonalityAnalysis(
        has_sufficient_data=True,
        has_2yr_pattern=has_2yr_pattern,
        pattern_strength=pattern_strength,
        pattern_label=pattern_label,
        analyzed_years=analyzed_years,
        best_pair=best_pair,
        all_pairs=all_pairs,
        recommended_buy_months=rec_buy_months,
        recommended_sell_months=rec_sell_months,
        primary_buy_month=primary_buy_month,
        primary_sell_month=primary_sell_month,
        months_until_next_buy=months_until_next_buy,
        is_currently_buy_season=is_currently_buy_season,
        prediction_headline=prediction_headline,
        prediction_detail=prediction_detail,
        monthly_stats=monthly_stats,
        thresholds_used=thresholds_used,
    )
