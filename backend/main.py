"""FastAPI application entry point for 株式通信簿 (Kabu Tsushinbo)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import (
    DEFAULT_SETTINGS,
    RAKUTEN_MARKETS,
    STYLE_PRESETS,
    get_public_settings,
    load_settings,
    load_watchlist,
    save_settings,
    save_watchlist,
)
from .data_fetcher import fetch_stock_bundle, test_external_api_connection
from .market_catalog import get_jpx_master_info, refresh_jpx_master, resolve_query_to_symbol, search_stocks
from .models import (
    AnnualTrendPoint,
    BatchScanRequest,
    NewsDisclosureItem,
    PricePoint,
    ReportCardResponse,
    SearchResult,
    SettingsUpdateRequest,
    WatchlistItem,
)
from .scoring_engine import _format_large_currency, _safe_float, compute_report_card
from .seasonality_engine import compute_seasonality
from .valuation_engine import compute_buy_verdict

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(
    title="株式通信簿 (Kabu Tsushinbo)",
    description="楽天証券取扱の日本・米国・アジア株を対象に、4軸通信簿・適正買値・過去3年周期性（買いの月予測）を算出するアプリ",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


async def build_report_card(query_or_symbol: str, market: str = "ALL", force_refresh: bool = False) -> ReportCardResponse:
    """Resolve query, fetch market bundle, and run scoring + valuation + seasonality engines."""
    symbol, _ = await resolve_query_to_symbol(query_or_symbol, market=market)
    bundle = await fetch_stock_bundle(symbol, force_refresh=force_refresh)
    settings = load_settings()

    score_res = compute_report_card(bundle, settings)
    valuation = compute_buy_verdict(bundle, settings, score_res["overall_score"])
    seasonality = compute_seasonality(bundle["monthly_series"], settings)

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
        data_sources_used=bundle["data_sources_used"],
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
    )


@app.get("/api/health")
async def health() -> Dict[str, Any]:
    return {"status": "ok", "app": "kabu-tsushinbo"}


@app.get("/api/markets")
async def get_markets() -> Dict[str, Any]:
    return {
        "markets": list(RAKUTEN_MARKETS.values()),
        "presets": list(STYLE_PRESETS.values()),
        "jpx_master": get_jpx_master_info(),
    }


@app.post("/api/jpx/refresh")
async def api_refresh_jpx() -> Dict[str, Any]:
    try:
        return await refresh_jpx_master()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"JPX銘柄マスタ更新に失敗しました: {exc}") from exc


@app.get("/api/search", response_model=List[SearchResult])
async def api_search(
    q: str = Query("", description="会社名・読み・銘柄コード"),
    market: str = Query("ALL", description="ALL | JP | US | HK | ASEAN | SG | TH | MY | ID"),
    limit: int = Query(12, ge=1, le=30),
) -> List[SearchResult]:
    return await search_stocks(q, market=market, limit=limit)


@app.get("/api/report/{query:path}", response_model=ReportCardResponse)
async def api_report(
    query: str,
    market: str = Query("ALL"),
    refresh: bool = Query(False),
) -> ReportCardResponse:
    try:
        return await build_report_card(query, market=market, force_refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"銘柄分析中にエラーが発生しました: {exc}") from exc


@app.post("/api/scan")
async def api_batch_scan(req: BatchScanRequest) -> Dict[str, Any]:
    """Batch scan watchlist or selected stocks for report card grades, buy verdicts, and 3-year seasonality."""
    symbols = req.symbols[:15] if req.symbols else [w["symbol"] for w in load_watchlist()[:12]]

    async def _one(sym: str) -> Dict[str, Any]:
        try:
            rc = await build_report_card(sym)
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
            }
        except Exception as exc:
            return {"ok": False, "symbol": sym, "error": str(exc)}

    results = await asyncio.gather(*[_one(s) for s in symbols])
    ok_items = [r for r in results if r.get("ok")]
    ok_items.sort(key=lambda x: (x["overall_score"], 1 if x["has_2yr_pattern"] else 0), reverse=True)
    return {"items": ok_items, "errors": [r for r in results if not r.get("ok")]}


@app.get("/api/settings")
async def api_get_settings() -> Dict[str, Any]:
    return {
        "settings": get_public_settings(),
        "presets": list(STYLE_PRESETS.values()),
    }


@app.put("/api/settings")
async def api_update_settings(req: SettingsUpdateRequest) -> Dict[str, Any]:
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
    if req.ui is not None:
        payload["ui"] = req.ui
    if req.data_sources is not None:
        # Preserve existing secrets if frontend sends masked placeholder (contains '*')
        clean_ds: Dict[str, Any] = {}
        for k, v in req.data_sources.items():
            if isinstance(v, str) and "*" in v and k in (
                "jquants_refresh_token",
                "jquants_password",
                "edinet_api_key",
                "finnhub_api_key",
                "alpha_vantage_api_key",
            ):
                continue
            clean_ds[k] = v
        payload["data_sources"] = clean_ds

    save_settings(payload)
    return {"ok": True, "settings": get_public_settings()}


@app.post("/api/settings/reset")
async def api_reset_settings() -> Dict[str, Any]:
    # Keep existing API keys when resetting scoring/valuation parameters
    current = load_settings()
    reset_data = dict(DEFAULT_SETTINGS)
    reset_data["data_sources"] = current.get("data_sources", DEFAULT_SETTINGS["data_sources"])
    save_settings(reset_data)
    return {"ok": True, "settings": get_public_settings()}


@app.post("/api/settings/test-api/{provider}")
async def api_test_provider(provider: str) -> Dict[str, Any]:
    settings = load_settings()
    return await test_external_api_connection(provider, settings.get("data_sources", {}))


@app.get("/api/watchlist", response_model=List[WatchlistItem])
async def api_get_watchlist() -> List[WatchlistItem]:
    return [WatchlistItem(**item) for item in load_watchlist()]


@app.post("/api/watchlist", response_model=List[WatchlistItem])
async def api_add_watchlist(item: WatchlistItem) -> List[WatchlistItem]:
    items = load_watchlist()
    sym = item.symbol.upper()
    if not any(x["symbol"].upper() == sym for x in items):
        items.insert(0, {"symbol": sym, "name": item.name, "market": item.market})
        save_watchlist(items)
    return [WatchlistItem(**x) for x in items]


@app.delete("/api/watchlist/{symbol}", response_model=List[WatchlistItem])
async def api_delete_watchlist(symbol: str) -> List[WatchlistItem]:
    sym = symbol.upper()
    items = [x for x in load_watchlist() if x["symbol"].upper() != sym]
    save_watchlist(items)
    return [WatchlistItem(**x) for x in items]


# Serve frontend assets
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
