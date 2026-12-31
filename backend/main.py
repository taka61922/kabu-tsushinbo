"""FastAPI application entry point for 株式通信簿 (Kabu Tsushinbo)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import RAKUTEN_MARKETS, STYLE_PRESETS
from .data_fetcher import fetch_stock_bundle, test_external_api_connection
from .firebase_service import (
    AuthUser,
    add_allowed_user,
    get_current_user_allow_unapproved,
    is_auth_required,
    list_allowed_users,
    load_firebase_web_config,
    load_user_ai_usage,
    load_user_settings,
    load_user_watchlist,
    mask_user_settings,
    record_user_ai_usage,
    remove_allowed_user,
    require_admin_user,
    require_allowed_user,
    reset_user_ai_usage,
    reset_user_settings,
    save_user_settings,
    save_user_watchlist,
)
from .gemini_service import (
    FEATURE_LABELS as AI_FEATURE_LABELS,
    GEMINI_PRICING_USD_PER_1M,
    generate_ai_chart_analysis,
    generate_ai_holistic_reeval,
    generate_ai_macro_fundamental,
    generate_ai_topdown_analysis,
    generate_ir_summary,
    generate_news_digest,
    generate_portfolio_review,
    generate_shikiho_comment,
)
from .market_intelligence import get_topdown_policy_feed, get_wallst_ratings_feed
from .technical_engine import get_technical_chart_data
from .jpx_market_data import get_major_indices_ohlc, get_market_overview, get_stock_jpx_context
from .market_catalog import get_catalog_entry, get_jpx_master_info, refresh_jpx_master, resolve_query_to_symbol, search_stocks
from .models import (
    AnnualTrendPoint,
    BatchScanRequest,
    NewsDisclosureItem,
    PricePoint,
    ReportCardResponse,
    SearchResult,
    SettingsUpdateRequest,
    WatchlistItem,
    WatchlistPatchRequest,
)
from .scoring_engine import _format_large_currency, _safe_float, compute_report_card
from .seasonality_engine import compute_seasonality
from .valuation_engine import compute_buy_verdict

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(
    title="株式通信簿 (Kabu Tsushinbo)",
    description="日本・米国・アジア・欧州など世界の上場株式を対象に、4軸通信簿・適正買値・過去3年周期性（買いの月予測）を算出するアプリ",
    version="1.3.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class AllowedUserCreateRequest(BaseModel):
    email: str
    note: str = ""


async def build_report_card(
    query_or_symbol: str,
    user_settings: Dict[str, Any],
    market: str = "ALL",
    force_refresh: bool = False,
) -> ReportCardResponse:
    """Resolve query, fetch market bundle, and run scoring + valuation + seasonality engines."""
    symbol, _ = await resolve_query_to_symbol(query_or_symbol, market=market)
    bundle = await fetch_stock_bundle(symbol, force_refresh=force_refresh, settings=user_settings)

    jpx_ctx, indices = await asyncio.gather(
        get_stock_jpx_context(bundle["symbol"], bundle["market"]),
        get_major_indices_ohlc(),
        return_exceptions=True,
    )
    if isinstance(jpx_ctx, Exception) or not isinstance(jpx_ctx, dict):
        jpx_ctx = {}
    if isinstance(indices, Exception) or not isinstance(indices, list):
        indices = []

    # Benchmark 1-year return comparison (Nikkei 225 for JP, S&P500 for US/Global, Hang Seng for HK, STOXX50 for EU)
    bench_sym = "^N225" if bundle["market"] == "JP" else ("^HSI" if bundle["market"] == "HK" else ("^STOXX50E" if bundle["market"] == "EU" else "^GSPC"))
    bench_item = next((x for x in indices if x.get("symbol") == bench_sym), None)
    stock_1y = (bundle.get("technical") or {}).get("return_1y_pct")
    benchmark_comparison: Dict[str, Any] = {}
    if bench_item and stock_1y is not None:
        b_ret = bench_item.get("return_1y_pct")
        benchmark_comparison = {
            "benchmark_symbol": bench_item["symbol"],
            "benchmark_label": bench_item["label"],
            "stock_return_1y_pct": stock_1y,
            "benchmark_return_1y_pct": b_ret,
            "alpha_1y_pct": round(stock_1y - b_ret, 1) if b_ret is not None else None,
        }

    score_res = compute_report_card(bundle, user_settings)
    valuation = compute_buy_verdict(bundle, user_settings, score_res["overall_score"])
    seasonality = compute_seasonality(bundle["monthly_series"], user_settings)

    info = bundle["info"]
    cur_price = bundle["current_price"]
    prev_close = bundle["previous_close"]
    change_pct = None
    if prev_close and prev_close > 0:
        change_pct = round(((cur_price / prev_close) - 1.0) * 100.0, 2)

    mcap = _safe_float(info.get("marketCap"))
    mcap_fmt = _format_large_currency(mcap, bundle["currency"], bundle["currency_symbol"])

    price_history = [
        PricePoint(date=p["date"], close=p["close"], volume=p.get("volume"))
        for p in bundle["monthly_series"][-38:]
    ]

    sources_used = list(bundle["data_sources_used"])
    if jpx_ctx.get("earnings_schedule") or jpx_ctx.get("short_positions"):
        sources_used.append("JPX公式公開データ（決算予定・空売り残高・3〜6hキャッシュ）")

    stock_type = _derive_stock_type(bundle["market"], bundle.get("market_label") or "")

    return ReportCardResponse(
        symbol=bundle["symbol"],
        name=bundle["name"],
        name_en=bundle["name_en"],
        market=bundle["market"],
        market_label=bundle["market_label"],
        rakuten_category=bundle["rakuten_category"],
        flag=bundle["flag"],
        exchange=bundle["exchange"],
        sector=bundle["sector"],
        industry=bundle["industry"],
        currency=bundle["currency"],
        currency_symbol=bundle["currency_symbol"],
        current_price=cur_price,
        previous_close=prev_close,
        change_pct=change_pct,
        market_cap=mcap,
        market_cap_formatted=mcap_fmt,
        generated_at=datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M"),
        data_sources_used=sources_used,
        overall_score=score_res["overall_score"],
        overall_grade=score_res["overall_grade"],
        overall_rating_5=score_res["overall_rating_5"],
        teacher_comment=score_res["teacher_comment"],
        strengths=score_res["strengths"],
        risks=score_res["risks"],
        pillars=score_res["pillars"],
        valuation=valuation,
        seasonality=seasonality,
        annual_trends=[AnnualTrendPoint(**t) for t in bundle["annual_trends"]],
        price_history_3y=price_history,
        news_disclosures=[NewsDisclosureItem(**n) for n in bundle["news_disclosures"]],
        company_summary=info.get("longBusinessSummary"),
        latest_ohlc=bundle.get("latest_ohlc") or {},
        jpx_context=jpx_ctx,
        benchmark_comparison=benchmark_comparison,
        stock_type=stock_type,
        turnaround_analysis=score_res.get("turnaround_analysis") or {},
        shikiho_sheet=score_res.get("shikiho_sheet") or {},
        recommended_preset=score_res.get("recommended_preset") or {},
    )


def _derive_stock_type(market: str, market_label: str) -> str:
    m = (market or "").upper()
    lbl = market_label or ""
    if m == "JP":
        if "プライム" in lbl:
            return "東証プライム"
        if "スタンダード" in lbl:
            return "東証スタンダード"
        if "グロース" in lbl:
            return "東証グロース"
        if "ETF" in lbl or "ETN" in lbl:
            return "ETF・ETN"
        if "REIT" in lbl or "不動産" in lbl:
            return "REIT"
        return "日本株（その他）"
    if m == "US":
        return "米国株"
    if m in ("HK", "TW", "KR", "SG", "IN", "TH", "MY", "ID", "VN", "PH"):
        return "アジア株"
    if m == "EU":
        return "欧州株"
    return "その他海外株"


# ---------------- Public Endpoints (Health & Public Firebase Web Config) ----------------


@app.get("/api/health")
async def health() -> Dict[str, Any]:
    return {"status": "ok", "app": "kabu-tsushinbo", "auth_required": is_auth_required()}


@app.get("/api/firebase-config")
async def api_firebase_config() -> Dict[str, Any]:
    cfg = load_firebase_web_config()
    return {
        "auth_required": is_auth_required(),
        "firebase_config": cfg if is_auth_required() else None,
    }


@app.get("/api/me")
async def api_me(user: AuthUser = Depends(get_current_user_allow_unapproved)) -> Dict[str, Any]:
    return {
        "authenticated": True,
        "authorized": user.is_allowed,
        "uid": user.uid,
        "email": user.email,
        "name": user.name,
        "picture": user.picture,
        "is_admin": user.is_admin,
        "auth_required": is_auth_required(),
    }


# ---------------- Authenticated & Allowlisted Stock Endpoints ----------------


@app.get("/api/market-overview")
async def api_market_overview(
    refresh: bool = Query(False),
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    """Cached JPX official market overview + Top-Down Policy feed + Wall St Bank Ratings."""
    ov, td, rt = await asyncio.gather(
        get_market_overview(),
        get_topdown_policy_feed(force_refresh=refresh),
        get_wallst_ratings_feed(force_refresh=refresh),
        return_exceptions=True,
    )
    out = dict(ov) if isinstance(ov, dict) else {}
    out["topdown_policy"] = td if isinstance(td, dict) else {"events": [], "themes": []}
    out["wallst_ratings"] = rt if isinstance(rt, dict) else {"items": [], "firms": []}
    return out


@app.get("/api/markets")
async def get_markets(user: AuthUser = Depends(require_allowed_user)) -> Dict[str, Any]:
    return {
        "markets": list(RAKUTEN_MARKETS.values()),
        "presets": list(STYLE_PRESETS.values()),
        "jpx_master": get_jpx_master_info(),
    }


@app.post("/api/jpx/refresh")
async def api_refresh_jpx(user: AuthUser = Depends(require_admin_user)) -> Dict[str, Any]:
    try:
        return await refresh_jpx_master()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"JPX銘柄マスタ更新に失敗しました: {exc}") from exc


@app.get("/api/search", response_model=List[SearchResult])
async def api_search(
    q: str = Query("", description="会社名・読み・銘柄コード"),
    market: str = Query("ALL", description="ALL | JP | US | HK | ASEAN | SG | TH | MY | ID"),
    limit: int = Query(12, ge=1, le=30),
    user: AuthUser = Depends(require_allowed_user),
) -> List[SearchResult]:
    return await search_stocks(q, market=market, limit=limit)


@app.get("/api/report/{query:path}", response_model=ReportCardResponse)
async def api_report(
    query: str,
    market: str = Query("ALL"),
    refresh: bool = Query(False),
    user: AuthUser = Depends(require_allowed_user),
) -> ReportCardResponse:
    try:
        user_settings = load_user_settings(user)
        return await build_report_card(query, user_settings=user_settings, market=market, force_refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"銘柄分析中にエラーが発生しました: {exc}") from exc


@app.post("/api/scan")
async def api_batch_scan(
    req: BatchScanRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    """Batch scan user's watchlist or selected stocks for report card grades, buy verdicts, and 3-year seasonality."""
    user_settings = load_user_settings(user)
    symbols = req.symbols[:15] if req.symbols else [w["symbol"] for w in load_user_watchlist(user)[:12]]

    async def _one(sym: str) -> Dict[str, Any]:
        try:
            rc = await build_report_card(sym, user_settings=user_settings)
            return {
                "ok": True,
                "symbol": rc.symbol,
                "name": rc.name,
                "market": rc.market,
                "flag": rc.flag,
                "currency_symbol": rc.currency_symbol,
                "currency": rc.currency,
                "current_price": rc.current_price,
                "change_pct": rc.change_pct,
                "overall_score": rc.overall_score,
                "overall_grade": rc.overall_grade,
                "overall_rating_5": rc.overall_rating_5,
                "pillar_grades": {p.id: {"grade": p.grade, "score": p.score} for p in rc.pillars},
                "verdict_code": rc.valuation.verdict_code,
                "verdict_label": rc.valuation.verdict_label,
                "target_buy_price": rc.valuation.target_buy_price,
                "fair_value": rc.valuation.fair_value,
                "upside_to_fair_pct": rc.valuation.upside_to_fair_pct,
                "has_2yr_pattern": rc.seasonality.has_2yr_pattern,
                "pattern_strength": rc.seasonality.pattern_strength,
                "primary_buy_month": rc.seasonality.primary_buy_month,
                "is_currently_buy_season": rc.seasonality.is_currently_buy_season,
                "best_pair_corr": rc.seasonality.best_pair.combined_corr if rc.seasonality.best_pair else None,
                "turnaround_score": (rc.turnaround_analysis or {}).get("score", 0),
                "turnaround_level": (rc.turnaround_analysis or {}).get("level", "none"),
                "stock_type": rc.stock_type,
                "sector": rc.sector,
                "shikiho_passed": (rc.shikiho_sheet or {}).get("passed_count"),
            }
        except Exception as exc:
            return {"ok": False, "symbol": sym, "error": str(exc)}

    results = await asyncio.gather(*[_one(s) for s in symbols])
    ok_items = [r for r in results if r.get("ok")]
    ok_items.sort(key=lambda x: (x["overall_score"], 1 if x["has_2yr_pattern"] else 0), reverse=True)
    return {"items": ok_items, "errors": [r for r in results if not r.get("ok")]}


# ---------------- Per-User Settings & Watchlist Endpoints ----------------


@app.get("/api/settings")
async def api_get_settings(user: AuthUser = Depends(require_allowed_user)) -> Dict[str, Any]:
    raw = load_user_settings(user)
    return {
        "settings": mask_user_settings(raw),
        "presets": list(STYLE_PRESETS.values()),
    }


@app.put("/api/settings")
async def api_update_settings(
    req: SettingsUpdateRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    if req.preset is not None:
        payload["preset"] = req.preset
        if req.preset in STYLE_PRESETS and req.weights is None and req.valuation_rules is None:
            p = STYLE_PRESETS[req.preset]
            payload["weights"] = dict(p["weights"])
            payload["valuation_rules"] = {
                "target_per_jp": p["target_per_jp"],
                "target_per_us": p["target_per_us"],
                "target_per_asia": p["target_per_asia"],
                "target_pbr": p["target_pbr"],
                "target_roe": p["target_roe"],
                "target_dividend_yield": p["target_dividend_yield"],
                "margin_of_safety_pct": p["margin_of_safety_pct"],
                "dcf_discount_rate": p["dcf_discount_rate"],
                "dcf_terminal_growth": p["dcf_terminal_growth"],
            }
    if req.weights is not None:
        payload["weights"] = req.weights
    if req.valuation_rules is not None:
        payload["valuation_rules"] = req.valuation_rules
    if req.seasonality_rules is not None:
        payload["seasonality_rules"] = req.seasonality_rules
    if req.ai_features is not None:
        payload["ai_features"] = req.ai_features
    if req.ui is not None:
        payload["ui"] = req.ui
    if req.data_sources is not None:
        clean_ds: Dict[str, Any] = {}
        for k, v in req.data_sources.items():
            if isinstance(v, str) and "*" in v and k in (
                "jquants_api_key",
                "jquants_refresh_token",
                "jquants_password",
                "edinet_api_key",
                "finnhub_api_key",
                "alpha_vantage_api_key",
                "gemini_api_key",
            ):
                continue
            clean_ds[k] = v
        payload["data_sources"] = clean_ds

    saved = save_user_settings(user, payload)
    return {"ok": True, "settings": mask_user_settings(saved)}


@app.post("/api/settings/reset")
async def api_reset_settings(user: AuthUser = Depends(require_allowed_user)) -> Dict[str, Any]:
    saved = reset_user_settings(user)
    return {"ok": True, "settings": mask_user_settings(saved)}


@app.post("/api/settings/test-api/{provider}")
async def api_test_provider(
    provider: str,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    settings = load_user_settings(user)
    return await test_external_api_connection(provider, settings.get("data_sources", {}))


def _normalize_watchlist_item(raw: Dict[str, Any]) -> WatchlistItem:
    sym = str(raw.get("symbol") or "").upper().strip()
    mkt = str(raw.get("market") or "US").upper().strip()
    sector = raw.get("sector")
    stock_type = raw.get("stock_type")
    if not stock_type or not sector:
        cat = get_catalog_entry(sym)
        if cat:
            if not sector and cat.get("sector"):
                sector = cat["sector"]
            if not stock_type:
                stock_type = _derive_stock_type(cat.get("market") or mkt, cat.get("market_label") or "")
    if not stock_type:
        stock_type = _derive_stock_type(mkt, "")
    stage = str(raw.get("stage") or "candidate")
    if stage not in ("candidate", "researching", "shortlist", "holding"):
        stage = "candidate"
    return WatchlistItem(
        symbol=sym,
        name=str(raw.get("name") or sym),
        market=mkt,
        favorite=bool(raw.get("favorite", False)),
        stage=stage,
        sector=sector,
        stock_type=stock_type,
        price=_safe_float(raw.get("price")),
        currency=raw.get("currency") or ("JPY" if mkt == "JP" else "USD"),
        currency_symbol=raw.get("currency_symbol") or ("¥" if mkt == "JP" else "$"),
        memo=str(raw.get("memo") or ""),
        tags=[str(t) for t in (raw.get("tags") or []) if str(t).strip()][:10],
        last_snapshot=raw.get("last_snapshot") if isinstance(raw.get("last_snapshot"), dict) else None,
        updated_at=raw.get("updated_at") or "",
    )


@app.get("/api/watchlist", response_model=List[WatchlistItem])
async def api_get_watchlist(user: AuthUser = Depends(require_allowed_user)) -> List[WatchlistItem]:
    return [_normalize_watchlist_item(item) for item in load_user_watchlist(user)]


@app.post("/api/watchlist", response_model=List[WatchlistItem])
async def api_add_watchlist(
    item: WatchlistItem,
    user: AuthUser = Depends(require_allowed_user),
) -> List[WatchlistItem]:
    items = [dict(x) for x in load_user_watchlist(user)]
    sym = item.symbol.upper().strip()
    now_str = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
    new_rec = _normalize_watchlist_item(item.model_dump()).model_dump()
    new_rec["updated_at"] = now_str
    idx = next((i for i, x in enumerate(items) if str(x.get("symbol", "")).upper() == sym), None)
    if idx is not None:
        merged = dict(items[idx])
        merged.update({k: v for k, v in new_rec.items() if v is not None and v != ""})
        merged["favorite"] = item.favorite
        merged["stage"] = new_rec["stage"]
        if item.memo is not None:
            merged["memo"] = item.memo
        if item.tags:
            merged["tags"] = new_rec["tags"]
        if item.last_snapshot:
            merged["last_snapshot"] = item.last_snapshot
        merged["updated_at"] = now_str
        items[idx] = merged
    else:
        items.insert(0, new_rec)
    save_user_watchlist(user, items)
    return [_normalize_watchlist_item(x) for x in items]


@app.patch("/api/watchlist/{symbol}", response_model=List[WatchlistItem])
async def api_patch_watchlist(
    symbol: str,
    patch: WatchlistPatchRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> List[WatchlistItem]:
    items = [dict(x) for x in load_user_watchlist(user)]
    sym = symbol.upper().strip()
    now_str = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
    idx = next((i for i, x in enumerate(items) if str(x.get("symbol", "")).upper() == sym), None)
    patch_dict = patch.model_dump(exclude_unset=True)
    if idx is not None:
        rec = dict(items[idx])
        rec.update(patch_dict)
        rec["updated_at"] = now_str
        items[idx] = _normalize_watchlist_item(rec).model_dump()
    else:
        base = {
            "symbol": sym,
            "name": patch_dict.get("name") or sym,
            "market": patch_dict.get("market") or ("JP" if sym.endswith(".T") else "US"),
            **patch_dict,
            "updated_at": now_str,
        }
        items.insert(0, _normalize_watchlist_item(base).model_dump())
    save_user_watchlist(user, items)
    return [_normalize_watchlist_item(x) for x in items]


@app.delete("/api/watchlist/{symbol}", response_model=List[WatchlistItem])
async def api_delete_watchlist(
    symbol: str,
    user: AuthUser = Depends(require_allowed_user),
) -> List[WatchlistItem]:
    sym = symbol.upper().strip()
    items = [x for x in load_user_watchlist(user) if str(x.get("symbol", "")).upper() != sym]
    save_user_watchlist(user, items)
    return [_normalize_watchlist_item(x) for x in items]


# ---------------- Gemini AI Analysis & Cost Tracking Endpoints ----------------


class AiShikihoRequest(BaseModel):
    symbol: str
    report_context: Dict[str, Any]


class AiNewsDigestRequest(BaseModel):
    symbol: str
    name: str
    news: List[Dict[str, Any]] = []


class AiPortfolioReviewRequest(BaseModel):
    filter_label: str = "お気に入り・管理リスト"
    items: List[Dict[str, Any]] = []


class AiIrSummaryRequest(BaseModel):
    symbol: str
    name: str
    text_content: str = ""
    pdf_base64: str = ""


def _resolve_ai_runtime(user: AuthUser, feature_flag: str) -> tuple[str, str, float]:
    settings = load_user_settings(user)
    ai_cfg = settings.get("ai_features") or {}
    if not ai_cfg.get("enabled", True):
        raise HTTPException(status_code=403, detail="AI機能が無効化されています。「⚙ 詳細設定 → ✨ AI設定・費用」で有効化してください。")
    if not ai_cfg.get(feature_flag, True):
        raise HTTPException(status_code=403, detail="このAI機能は設定で無効化されています。「⚙ 詳細設定 → ✨ AI設定・費用」で有効化してください。")
    api_key = ((settings.get("data_sources") or {}).get("gemini_api_key") or "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="Gemini APIキーが未設定です。「⚙ 詳細設定 → 外部API連携」で設定してください。")
    model = str(ai_cfg.get("model") or "gemini-3.5-flash-lite")
    usd_jpy = float(ai_cfg.get("usd_jpy_rate") or 155.0)
    return api_key, model, usd_jpy


@app.get("/api/ai/usage")
async def api_get_ai_usage(user: AuthUser = Depends(require_allowed_user)) -> Dict[str, Any]:
    settings = load_user_settings(user)
    ai_cfg = settings.get("ai_features") or {}
    usd_jpy = float(ai_cfg.get("usd_jpy_rate") or 155.0)
    usage = load_user_ai_usage(user)
    ym = datetime.now(timezone.utc).astimezone().strftime("%Y-%m")
    month_cur = (usage.get("monthly") or {}).get(ym) or {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
    return {
        "usage": usage,
        "current_month": ym,
        "current_month_usage": month_cur,
        "usd_jpy_rate": usd_jpy,
        "feature_labels": AI_FEATURE_LABELS,
        "pricing_per_1m_usd": {k: {"input": v[0], "output": v[1]} for k, v in GEMINI_PRICING_USD_PER_1M.items()},
    }


@app.post("/api/ai/usage/reset")
async def api_reset_ai_usage(user: AuthUser = Depends(require_allowed_user)) -> Dict[str, Any]:
    fresh = reset_user_ai_usage(user)
    return {"ok": True, "usage": fresh}


@app.post("/api/ai/shikiho-comment")
async def api_ai_shikiho_comment(
    req: AiShikihoRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    api_key, model, usd_jpy = _resolve_ai_runtime(user, "enable_shikiho_comment")
    try:
        result, call_usage = await generate_shikiho_comment(api_key, model, req.report_context)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    total_usage = record_user_ai_usage(
        user,
        feature="shikiho_comment",
        symbol=req.symbol.upper(),
        model=call_usage["model"],
        input_tokens=call_usage["input_tokens"],
        output_tokens=call_usage["output_tokens"],
        cost_usd=call_usage["cost_usd"],
    )
    call_usage["cost_jpy"] = round(call_usage["cost_usd"] * usd_jpy, 2)
    return {"ok": True, "result": result, "call_usage": call_usage, "total_usage": total_usage}


@app.post("/api/ai/news-digest")
async def api_ai_news_digest(
    req: AiNewsDigestRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    api_key, model, usd_jpy = _resolve_ai_runtime(user, "enable_news_digest")
    if not req.news:
        raise HTTPException(status_code=400, detail="分析対象のニュースがありません。")
    try:
        result, call_usage = await generate_news_digest(api_key, model, req.symbol, req.name, req.news)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    total_usage = record_user_ai_usage(
        user,
        feature="news_digest",
        symbol=req.symbol.upper(),
        model=call_usage["model"],
        input_tokens=call_usage["input_tokens"],
        output_tokens=call_usage["output_tokens"],
        cost_usd=call_usage["cost_usd"],
    )
    call_usage["cost_jpy"] = round(call_usage["cost_usd"] * usd_jpy, 2)
    return {"ok": True, "result": result, "call_usage": call_usage, "total_usage": total_usage}


@app.post("/api/ai/portfolio-review")
async def api_ai_portfolio_review(
    req: AiPortfolioReviewRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    api_key, model, usd_jpy = _resolve_ai_runtime(user, "enable_portfolio_review")
    items = req.items or [x.model_dump() for x in [_normalize_watchlist_item(w) for w in load_user_watchlist(user)]]
    if not items:
        raise HTTPException(status_code=400, detail="総評対象の銘柄が登録されていません。")
    try:
        result, call_usage = await generate_portfolio_review(api_key, model, req.filter_label, items)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    total_usage = record_user_ai_usage(
        user,
        feature="portfolio_review",
        symbol=f"LIST({len(items)})",
        model=call_usage["model"],
        input_tokens=call_usage["input_tokens"],
        output_tokens=call_usage["output_tokens"],
        cost_usd=call_usage["cost_usd"],
    )
    call_usage["cost_jpy"] = round(call_usage["cost_usd"] * usd_jpy, 2)
    return {"ok": True, "result": result, "call_usage": call_usage, "total_usage": total_usage}


@app.post("/api/ai/ir-summary")
async def api_ai_ir_summary(
    req: AiIrSummaryRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    api_key, model, usd_jpy = _resolve_ai_runtime(user, "enable_ir_summary")
    try:
        result, call_usage = await generate_ir_summary(
            api_key,
            model,
            req.symbol,
            req.name,
            text_content=req.text_content,
            pdf_base64=req.pdf_base64,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    total_usage = record_user_ai_usage(
        user,
        feature="ir_summary",
        symbol=req.symbol.upper(),
        model=call_usage["model"],
        input_tokens=call_usage["input_tokens"],
        output_tokens=call_usage["output_tokens"],
        cost_usd=call_usage["cost_usd"],
    )
    call_usage["cost_jpy"] = round(call_usage["cost_usd"] * usd_jpy, 2)
    return {"ok": True, "result": result, "call_usage": call_usage, "total_usage": total_usage}


@app.get("/api/technical/{symbol:path}")
async def api_technical_chart(
    symbol: str,
    refresh: bool = Query(False),
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    try:
        return await get_technical_chart_data(symbol, force_refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"詳細テクニカルチャート取得エラー: {exc}") from exc


class AiChartAnalysisRequest(BaseModel):
    symbol: str
    name: str
    currency: str = "JPY"
    active_tf: str = "3m"
    model_override: Optional[str] = None


class AiMacroFundamentalRequest(BaseModel):
    symbol: str
    context: Dict[str, Any]


class AiTopdownRequest(BaseModel):
    model_override: Optional[str] = None


@app.post("/api/ai/chart-analysis")
async def api_ai_chart_analysis(
    req: AiChartAnalysisRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    api_key, default_model, usd_jpy = _resolve_ai_runtime(user, "enable_chart_analysis")
    eff_model = (req.model_override or "").strip() or default_model
    try:
        tech_data = await get_technical_chart_data(req.symbol)
        all_tfs = tech_data.get("timeframes") or {}
        core_keys = ["2w", "1m", "3m", "6m", "1y", "3y"]
        if req.active_tf in all_tfs and req.active_tf not in core_keys:
            core_keys.append(req.active_tf)
        tf_summaries = {}
        for k in core_keys:
            v = all_tfs.get(k)
            if not v:
                continue
            sm = dict(v.get("summary") or {})
            sm.pop("volume_profile", None)  # keep poc_price, drop raw histogram bins to save tokens
            tf_summaries[k] = {
                "label": v.get("label"),
                "count": v.get("count"),
                "summary": sm,
            }
        result, call_usage = await generate_ai_chart_analysis(
            api_key, eff_model, req.symbol, req.name, req.currency, req.active_tf, tf_summaries
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    total_usage = record_user_ai_usage(
        user,
        feature="chart_analysis",
        symbol=req.symbol.upper(),
        model=call_usage["model"],
        input_tokens=call_usage["input_tokens"],
        output_tokens=call_usage["output_tokens"],
        cost_usd=call_usage["cost_usd"],
    )
    call_usage["cost_jpy"] = round(call_usage["cost_usd"] * usd_jpy, 2)
    return {"ok": True, "result": result, "call_usage": call_usage, "total_usage": total_usage}


@app.post("/api/ai/topdown-analysis")
async def api_ai_topdown_analysis(
    req: AiTopdownRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    api_key, default_model, usd_jpy = _resolve_ai_runtime(user, "enable_macro_fundamental")
    eff_model = (req.model_override or "").strip() or default_model
    try:
        td = await get_topdown_policy_feed()
        events = td.get("events") or []
        if not events:
            raise ValueError("分析対象の要人・政策ニュースが取得できませんでした。")
        result, call_usage = await generate_ai_topdown_analysis(api_key, eff_model, events)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    total_usage = record_user_ai_usage(
        user,
        feature="macro_fundamental",
        symbol="TOPDOWN",
        model=call_usage["model"],
        input_tokens=call_usage["input_tokens"],
        output_tokens=call_usage["output_tokens"],
        cost_usd=call_usage["cost_usd"],
    )
    call_usage["cost_jpy"] = round(call_usage["cost_usd"] * usd_jpy, 2)
    return {"ok": True, "result": result, "call_usage": call_usage, "total_usage": total_usage}


@app.post("/api/ai/macro-fundamental")
async def api_ai_macro_fundamental(
    req: AiMacroFundamentalRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    api_key, model, usd_jpy = _resolve_ai_runtime(user, "enable_macro_fundamental")
    try:
        result, call_usage = await generate_ai_macro_fundamental(api_key, model, req.context)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    total_usage = record_user_ai_usage(
        user,
        feature="macro_fundamental",
        symbol=req.symbol.upper(),
        model=call_usage["model"],
        input_tokens=call_usage["input_tokens"],
        output_tokens=call_usage["output_tokens"],
        cost_usd=call_usage["cost_usd"],
    )
    call_usage["cost_jpy"] = round(call_usage["cost_usd"] * usd_jpy, 2)
    return {"ok": True, "result": result, "call_usage": call_usage, "total_usage": total_usage}


class AiHolisticReevalRequest(BaseModel):
    symbol: str
    base_report: Dict[str, Any]
    recent_news: List[Dict[str, Any]] = []
    prior_ai_analyses: Dict[str, Any] = {}
    model_override: Optional[str] = None


@app.post("/api/ai/holistic-reeval")
async def api_ai_holistic_reeval(
    req: AiHolisticReevalRequest,
    user: AuthUser = Depends(require_allowed_user),
) -> Dict[str, Any]:
    settings = load_user_settings(user)
    ai_cfg = settings.get("ai_features") or {}
    if not ai_cfg.get("enabled", True):
        raise HTTPException(status_code=403, detail="AI機能が無効化されています。「⚙ 詳細設定 → ✨ AI設定・費用」で有効化してください。")
    api_key = ((settings.get("data_sources") or {}).get("gemini_api_key") or "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="Gemini APIキーが未設定です。「⚙ 詳細設定 → 外部API連携」で設定してください。")
    eff_model = (req.model_override or "").strip() or str(ai_cfg.get("model") or "gemini-3.5-flash-lite")
    usd_jpy = float(ai_cfg.get("usd_jpy_rate") or 155.0)

    # Enrich automatically with cached current-affairs/policy feed + live technical snapshot
    macro_events: List[Dict[str, Any]] = []
    tech_snap: Dict[str, Any] = {}
    try:
        td_res, tech_res = await asyncio.gather(
            get_topdown_policy_feed(),
            get_technical_chart_data(req.symbol),
            return_exceptions=True,
        )
        if isinstance(td_res, dict):
            macro_events = [
                {"title": e.get("title"), "theme": e.get("theme_name"), "published_at": e.get("published_at")}
                for e in (td_res.get("events") or [])[:10]
            ]
        if isinstance(tech_res, dict):
            tfs = tech_res.get("timeframes") or {}
            for k in ("1m", "3m", "1y", "3y"):
                v = tfs.get(k)
                if not v:
                    continue
                sm = dict(v.get("summary") or {})
                sm.pop("volume_profile", None)
                tech_snap[k] = {
                    "label": v.get("label"),
                    "trend": sm.get("trend"),
                    "return_pct": sm.get("period_return_pct"),
                    "rsi14": sm.get("rsi14"),
                    "adx14": sm.get("adx14"),
                    "obv_trend": sm.get("obv_trend"),
                    "poc_price": sm.get("poc_price"),
                    "support": sm.get("support"),
                    "resistance": sm.get("resistance"),
                    "crosses": sm.get("crosses"),
                }
    except Exception:
        pass

    payload = {
        "symbol": req.symbol.upper(),
        "base_report": req.base_report,
        "recent_stock_news": (req.recent_news or [])[:14],
        "current_affairs_policy_news": macro_events,
        "technical_snapshot": tech_snap,
        "prior_ai_analyses": req.prior_ai_analyses or {},
    }

    try:
        result, call_usage = await generate_ai_holistic_reeval(api_key, eff_model, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    total_usage = record_user_ai_usage(
        user,
        feature="holistic_reeval",
        symbol=req.symbol.upper(),
        model=call_usage["model"],
        input_tokens=call_usage["input_tokens"],
        output_tokens=call_usage["output_tokens"],
        cost_usd=call_usage["cost_usd"],
    )
    call_usage["cost_jpy"] = round(call_usage["cost_usd"] * usd_jpy, 2)
    return {
        "ok": True,
        "result": result,
        "included_prior_keys": list((req.prior_ai_analyses or {}).keys()),
        "call_usage": call_usage,
        "total_usage": total_usage,
    }


# ---------------- Admin-Only Allowlist Management Endpoints ----------------


@app.get("/api/admin/allowed-users")
async def api_admin_list_users(admin: AuthUser = Depends(require_admin_user)) -> Dict[str, Any]:
    return {"users": list_allowed_users()}


@app.post("/api/admin/allowed-users")
async def api_admin_add_user(
    req: AllowedUserCreateRequest,
    admin: AuthUser = Depends(require_admin_user),
) -> Dict[str, Any]:
    return {"ok": True, "users": add_allowed_user(req.email, req.note, admin)}


@app.delete("/api/admin/allowed-users/{email:path}")
async def api_admin_remove_user(
    email: str,
    admin: AuthUser = Depends(require_admin_user),
) -> Dict[str, Any]:
    return {"ok": True, "users": remove_allowed_user(email)}


# ---------------- Static Frontend Serving ----------------

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/favicon.ico", status_code=204)
async def favicon() -> None:
    return None


@app.get("/")
async def serve_index() -> FileResponse:
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not built yet.")
    return FileResponse(str(index_path))
