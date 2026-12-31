"""Pydantic schemas for Kabu Tsushinbo API."""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class SearchResult(BaseModel):
    symbol: str
    name: str
    name_en: Optional[str] = None
    market: str
    market_label: str
    rakuten_category: str
    flag: str
    exchange: Optional[str] = None
    sector: Optional[str] = None
    source: str = "catalog"


class MetricItem(BaseModel):
    key: str
    label: str
    value: Optional[float] = None
    formatted: str
    benchmark: str
    score: float  # 0-100
    status: str  # excellent | good | neutral | caution | weak | na
    comment: str


class PillarScore(BaseModel):
    id: str  # earnings | financial | valuation | disclosure
    title: str
    subtitle: str
    score: float  # 0-100
    grade: str  # S | A | B | C | D
    rating_5: int  # 1-5 通信簿5段階評定
    weight_pct: float
    summary: str
    metrics: List[MetricItem]
    highlights: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class NewsDisclosureItem(BaseModel):
    title: str
    source: str
    published_at: str
    url: str
    category: str  # disclosure | earnings | dividend | news | catalyst
    sentiment: str  # positive | negative | neutral
    matched_keywords: List[str] = Field(default_factory=list)


class ValuationModelBreakdown(BaseModel):
    id: str
    name: str
    fair_price: Optional[float] = None
    buy_price: Optional[float] = None
    weight: float = 0.0
    available: bool = False
    formula: str
    note: str


class BuyVerdict(BaseModel):
    current_price: float
    currency: str
    currency_symbol: str
    fair_value: Optional[float] = None
    target_buy_price: Optional[float] = None
    strong_buy_price: Optional[float] = None
    sell_target_price: Optional[float] = None
    margin_of_safety_pct: float
    upside_to_fair_pct: Optional[float] = None
    gap_to_buy_pct: Optional[float] = None
    verdict_code: str  # STRONG_BUY | BUY | HOLD_WAIT | OVERVALUED | INSUFFICIENT
    verdict_label: str
    action_headline: str
    action_detail: str
    price_zones: Dict[str, Optional[float]] = Field(default_factory=dict)
    models: List[ValuationModelBreakdown] = Field(default_factory=list)
    technical_context: Dict[str, Any] = Field(default_factory=dict)


class YearPairSimilarity(BaseModel):
    year_a: int
    year_b: int
    return_corr: Optional[float] = None
    level_corr: Optional[float] = None
    combined_corr: Optional[float] = None
    direction_match_pct: Optional[float] = None
    matched_months: int = 0
    compared_months: int = 0
    is_similar: bool = False


class MonthlyStat(BaseModel):
    month: int  # 1-12
    label: str  # 1月..12月
    avg_return_pct: Optional[float] = None
    matched_pair_avg_return_pct: Optional[float] = None
    win_rate_pct: Optional[float] = None
    avg_relative_level: Optional[float] = None  # annual normalized level (100=year avg)
    forward_2m_return_pct: Optional[float] = None
    buy_score: float = 0.0
    sell_score: float = 0.0
    yearly_returns: Dict[str, Optional[float]] = Field(default_factory=dict)
    yearly_levels: Dict[str, Optional[float]] = Field(default_factory=dict)


class SeasonalityAnalysis(BaseModel):
    has_sufficient_data: bool
    has_2yr_pattern: bool
    pattern_strength: str  # strong | moderate | weak | none
    pattern_label: str
    analyzed_years: List[int] = Field(default_factory=list)
    best_pair: Optional[YearPairSimilarity] = None
    all_pairs: List[YearPairSimilarity] = Field(default_factory=list)
    recommended_buy_months: List[int] = Field(default_factory=list)
    recommended_sell_months: List[int] = Field(default_factory=list)
    primary_buy_month: Optional[int] = None
    primary_sell_month: Optional[int] = None
    months_until_next_buy: Optional[int] = None
    is_currently_buy_season: bool = False
    prediction_headline: str
    prediction_detail: str
    monthly_stats: List[MonthlyStat] = Field(default_factory=list)
    thresholds_used: Dict[str, Any] = Field(default_factory=dict)


class AnnualTrendPoint(BaseModel):
    year: str
    revenue: Optional[float] = None
    operating_income: Optional[float] = None
    net_income: Optional[float] = None
    operating_margin_pct: Optional[float] = None
    operating_cash_flow: Optional[float] = None
    free_cash_flow: Optional[float] = None
    total_assets: Optional[float] = None
    stockholders_equity: Optional[float] = None
    total_debt: Optional[float] = None
    cash_equivalents: Optional[float] = None


class PricePoint(BaseModel):
    date: str
    close: float
    volume: Optional[float] = None


class ReportCardResponse(BaseModel):
    symbol: str
    name: str
    name_en: Optional[str] = None
    market: str
    market_label: str
    rakuten_category: str
    flag: str
    exchange: Optional[str] = None
    sector: Optional[str] = None
    industry: Optional[str] = None
    currency: str
    currency_symbol: str
    current_price: float
    previous_close: Optional[float] = None
    change_pct: Optional[float] = None
    market_cap: Optional[float] = None
    market_cap_formatted: str
    generated_at: str
    data_sources_used: List[str] = Field(default_factory=list)

    # 総合通信簿
    overall_score: float
    overall_grade: str  # S | A | B | C | D
    overall_rating_5: int
    teacher_comment: str
    strengths: List[str]
    risks: List[str]

    # 4軸通信簿
    pillars: List[PillarScore]

    # 買い判定 & 適正買値
    valuation: BuyVerdict

    # 3年周期性 & 買いの月予測
    seasonality: SeasonalityAnalysis

    # 補足チャート・明細データ
    annual_trends: List[AnnualTrendPoint] = Field(default_factory=list)
    price_history_3y: List[PricePoint] = Field(default_factory=list)
    news_disclosures: List[NewsDisclosureItem] = Field(default_factory=list)
    company_summary: Optional[str] = None
    latest_ohlc: Dict[str, Any] = Field(default_factory=dict)
    jpx_context: Dict[str, Any] = Field(default_factory=dict)
    benchmark_comparison: Dict[str, Any] = Field(default_factory=dict)
    stock_type: Optional[str] = None
    turnaround_analysis: Dict[str, Any] = Field(default_factory=dict)
    shikiho_sheet: Dict[str, Any] = Field(default_factory=dict)
    recommended_preset: Dict[str, Any] = Field(default_factory=dict)


class WatchlistItem(BaseModel):
    symbol: str
    name: str
    market: str
    favorite: bool = False
    stage: str = "candidate"  # candidate | researching | shortlist | holding
    sector: Optional[str] = None
    stock_type: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    currency_symbol: Optional[str] = None
    memo: str = ""
    tags: List[str] = Field(default_factory=list)
    last_snapshot: Optional[Dict[str, Any]] = None
    updated_at: Optional[str] = None


class WatchlistPatchRequest(BaseModel):
    name: Optional[str] = None
    market: Optional[str] = None
    favorite: Optional[bool] = None
    stage: Optional[str] = None
    sector: Optional[str] = None
    stock_type: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    currency_symbol: Optional[str] = None
    memo: Optional[str] = None
    tags: Optional[List[str]] = None
    last_snapshot: Optional[Dict[str, Any]] = None


class SettingsUpdateRequest(BaseModel):
    preset: Optional[str] = None
    weights: Optional[Dict[str, float]] = None
    valuation_rules: Optional[Dict[str, Any]] = None
    seasonality_rules: Optional[Dict[str, Any]] = None
    data_sources: Optional[Dict[str, Any]] = None
    ai_features: Optional[Dict[str, Any]] = None
    ui: Optional[Dict[str, Any]] = None


class BatchScanRequest(BaseModel):
    symbols: List[str] = Field(default_factory=list)
