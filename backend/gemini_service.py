"""Google Gemini API integration (pure httpx) for Kabu Tsushinbo AI features + token/cost tracking."""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .config import DATA_DIR

AI_USAGE_PATH = DATA_DIR / "ai_usage.json"

# Official Gemini API paid-tier pricing per 1,000,000 tokens (USD)
# (Note: Google AI Studio Free Tier is $0 within free quota; we show paid-tier equivalent for cost visibility.)
GEMINI_PRICING_USD_PER_1M: Dict[str, Tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash": (0.30, 2.50),
    "gemini-3.5-pro": (1.25, 10.00),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
}

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
_DEPRECATED_MODEL_MAP: Dict[str, str] = {
    "gemini-2.5-flash": "gemini-3.5-flash-lite",
    "gemini-2.0-flash": "gemini-3.5-flash-lite",
}

FEATURE_LABELS: Dict[str, str] = {
    "shikiho_comment": "① AI四季報風コメント",
    "news_digest": "② AIニュース深掘り",
    "portfolio_review": "③ AIポートフォリオ総評",
    "ir_summary": "④ AI決算短信・IR要約",
    "chart_analysis": "⑤ AIチャート分析（多時間軸＋未来6期間予想）",
    "macro_fundamental": "⑥ AIファンダメンタル・業界・経済・政治社会分析",
    "holistic_reeval": "⑦ AI総合再評価（ニュース・時事・チャート統合）",
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_rate, out_rate = GEMINI_PRICING_USD_PER_1M.get(model, (0.10, 0.40))
    cost = (max(0, input_tokens) * in_rate + max(0, output_tokens) * out_rate) / 1_000_000.0
    return round(cost, 6)


def empty_usage_record() -> Dict[str, Any]:
    return {
        "total_calls": 0,
        "total_input_tokens": 0,
        "total_output_tokens": 0,
        "total_cost_usd": 0.0,
        "monthly": {},
        "by_feature": {},
        "recent_logs": [],
    }


def merge_usage_record(
    current: Dict[str, Any],
    *,
    feature: str,
    symbol: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
) -> Dict[str, Any]:
    rec = empty_usage_record()
    if isinstance(current, dict):
        rec["total_calls"] = int(current.get("total_calls") or 0)
        rec["total_input_tokens"] = int(current.get("total_input_tokens") or 0)
        rec["total_output_tokens"] = int(current.get("total_output_tokens") or 0)
        rec["total_cost_usd"] = float(current.get("total_cost_usd") or 0.0)
        rec["monthly"] = dict(current.get("monthly") or {})
        rec["by_feature"] = dict(current.get("by_feature") or {})
        rec["recent_logs"] = list(current.get("recent_logs") or [])

    now_dt = datetime.now(timezone.utc).astimezone()
    ym = now_dt.strftime("%Y-%m")
    ts = now_dt.strftime("%Y-%m-%d %H:%M")

    rec["total_calls"] += 1
    rec["total_input_tokens"] += input_tokens
    rec["total_output_tokens"] += output_tokens
    rec["total_cost_usd"] = round(rec["total_cost_usd"] + cost_usd, 6)

    m_cur = dict(rec["monthly"].get(ym) or {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
    m_cur["calls"] = int(m_cur.get("calls") or 0) + 1
    m_cur["input_tokens"] = int(m_cur.get("input_tokens") or 0) + input_tokens
    m_cur["output_tokens"] = int(m_cur.get("output_tokens") or 0) + output_tokens
    m_cur["cost_usd"] = round(float(m_cur.get("cost_usd") or 0.0) + cost_usd, 6)
    rec["monthly"][ym] = m_cur

    f_cur = dict(rec["by_feature"].get(feature) or {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
    f_cur["calls"] = int(f_cur.get("calls") or 0) + 1
    f_cur["input_tokens"] = int(f_cur.get("input_tokens") or 0) + input_tokens
    f_cur["output_tokens"] = int(f_cur.get("output_tokens") or 0) + output_tokens
    f_cur["cost_usd"] = round(float(f_cur.get("cost_usd") or 0.0) + cost_usd, 6)
    rec["by_feature"][feature] = f_cur

    rec["recent_logs"].insert(
        0,
        {
            "timestamp": ts,
            "feature": feature,
            "feature_label": FEATURE_LABELS.get(feature, feature),
            "symbol": symbol,
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
        },
    )
    rec["recent_logs"] = rec["recent_logs"][:25]
    return rec


def load_local_ai_usage() -> Dict[str, Any]:
    if AI_USAGE_PATH.exists():
        try:
            d = json.loads(AI_USAGE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return empty_usage_record()


def save_local_ai_usage(usage: Dict[str, Any]) -> Dict[str, Any]:
    AI_USAGE_PATH.write_text(json.dumps(usage, ensure_ascii=False, indent=2), encoding="utf-8")
    return usage


async def _discover_fallback_model(client: httpx.AsyncClient, api_key: str) -> Optional[str]:
    """Query available models for this API key and pick the best Flash generateContent model."""
    try:
        r = await client.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": api_key})
        if r.status_code != 200:
            return None
        models = r.json().get("models") or []
        candidates: List[str] = []
        for m in models:
            methods = m.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            name = str(m.get("name") or "").replace("models/", "")
            if name.startswith("gemini-") and "embedding" not in name and "tts" not in name and "image" not in name:
                candidates.append(name)
        for pref in ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3-flash", "gemini-2.5-flash-lite"):
            if pref in candidates:
                return pref
        flash_cands = [c for c in candidates if "flash" in c]
        return flash_cands[-1] if flash_cands else (candidates[0] if candidates else None)
    except Exception:
        return None


async def _call_gemini_json(
    api_key: str,
    model: str,
    system_instruction: str,
    parts: List[Dict[str, Any]],
    temperature: float = 0.25,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Call Gemini generateContent expecting JSON output and return (parsed_json, call_usage)."""
    key = (api_key or "").strip()
    if not key:
        raise ValueError("Gemini APIキーが未設定です。右上の「⚙ 詳細設定 → 外部API連携」から設定してください。")

    model_name = (model or DEFAULT_GEMINI_MODEL).strip()
    model_name = _DEPRECATED_MODEL_MAP.get(model_name, model_name)

    payload = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
            "maxOutputTokens": 2048,
        },
    }

    async with httpx.AsyncClient(timeout=45.0) as client:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        resp = await client.post(url, params={"key": key}, json=payload)

        # Automatic 404 fallback to latest available Flash model
        if resp.status_code == 404:
            fallback = DEFAULT_GEMINI_MODEL if model_name != DEFAULT_GEMINI_MODEL else await _discover_fallback_model(client, key)
            if fallback and fallback != model_name:
                model_name = fallback
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
                resp = await client.post(url, params={"key": key}, json=payload)
            if resp.status_code == 404:
                discovered = await _discover_fallback_model(client, key)
                if discovered and discovered != model_name:
                    model_name = discovered
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
                    resp = await client.post(url, params={"key": key}, json=payload)

    if resp.status_code != 200:
        detail = ""
        try:
            err_json = resp.json()
            detail = (err_json.get("error") or {}).get("message") or resp.text[:240]
        except Exception:
            detail = resp.text[:240]
        raise ValueError(f"Gemini API エラー (HTTP {resp.status_code}): {detail}")

    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise ValueError("Gemini API から応答テキストが返却されませんでした。")

    text_out = ""
    for part in (candidates[0].get("content") or {}).get("parts") or []:
        if isinstance(part.get("text"), str):
            text_out += part["text"]
    text_out = text_out.strip()
    if text_out.startswith("```"):
        text_out = text_out.strip("`")
        if text_out.lower().startswith("json"):
            text_out = text_out[4:].strip()

    def _safe_parse_json(raw_txt: str) -> Dict[str, Any]:
        try:
            obj = json.loads(raw_txt)
            return obj if isinstance(obj, dict) else {"raw_text": raw_txt}
        except Exception:
            pass
        # Fix common LLM JSON quirks: leading '+' on numbers (e.g. "score_delta": +0.7) and trailing commas
        cleaned = re.sub(r'(:\s*)\+(\d)', r'\1\2', raw_txt)
        cleaned = re.sub(r',\s*([}\]])', r'\1', cleaned)
        try:
            obj = json.loads(cleaned)
            return obj if isinstance(obj, dict) else {"raw_text": raw_txt}
        except Exception:
            return {"raw_text": raw_txt}

    parsed = _safe_parse_json(text_out)

    um = data.get("usageMetadata") or {}
    in_tok = int(um.get("promptTokenCount") or 0)
    cand_tok = int(um.get("candidatesTokenCount") or 0)
    thought_tok = int(um.get("thoughtsTokenCount") or 0)
    out_tok = cand_tok + thought_tok
    cost_usd = estimate_cost_usd(model_name, in_tok, out_tok)

    call_usage = {
        "model": model_name,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": in_tok + out_tok,
        "cost_usd": cost_usd,
    }
    return parsed, call_usage


async def generate_shikiho_comment(
    api_key: str,
    model: str,
    report_context: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Feature 1: AI Shikiho-style headline & turnaround/change-point commentary."""
    sys_prompt = (
        "あなたは会社四季報の熟練記者かつ証券アナリストです。"
        "与えられた企業の財務・通信簿・変化点データと直近ニュースから、日本語で簡潔かつ鋭い分析をJSONで返してください。"
        "投資助言（売買の断定・推奨）は避け、客観的なシナリオとリスクとして記述してください。"
        '出力JSONスキーマ: {"headline_tags": ["【見出し1】", "【見出し2】"], "shikiho_comment": "四季報コメント風2〜3文", "bull_scenario": "上振れ・注目変化点シナリオ（2文）", "bear_risk": "崩れるリスク・撤退確認ポイント（2文）", "watch_trigger": "次回決算で確認すべき最重要KPI（1文）"}'
    )
    user_text = f"以下の銘柄データを分析してください:\n{json.dumps(report_context, ensure_ascii=False)}"
    return await _call_gemini_json(api_key, model, sys_prompt, [{"text": user_text}])


async def generate_news_digest(
    api_key: str,
    model: str,
    symbol: str,
    name: str,
    news_items: List[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Feature 2: AI News & Disclosure deep-dive with noise filtering."""
    sys_prompt = (
        "あなたは株式ニュース・適時開示の編集デスクです。"
        "与えられたニュース見出し一覧から、株価に本質的に影響する『本物の材料』と『ノイズ・重複』を仕分けし、日本語JSONで返してください。"
        '出力JSONスキーマ: {"overall_tone": "全体のニュース温度感（2文）", "material_items": [{"title": "要約見出し", "impact": "positive|negative|neutral", "reason": "株価・業績への意味合い（1文）"}], "noise_filtered_count": 0, "key_theme": "今の主軸テーマ（短文）"}'
    )
    compact_news = [
        {
            "title": n.get("title"),
            "source": n.get("source"),
            "published_at": n.get("published_at"),
            "category": n.get("category"),
        }
        for n in (news_items or [])[:18]
    ]
    user_text = f"銘柄: {name} ({symbol})\nニュース一覧:\n{json.dumps(compact_news, ensure_ascii=False)}"
    return await _call_gemini_json(api_key, model, sys_prompt, [{"text": user_text}])


async def generate_portfolio_review(
    api_key: str,
    model: str,
    filter_label: str,
    items: List[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Feature 3: AI Portfolio / Shortlist (厳選30銘柄) review."""
    sys_prompt = (
        "あなたは個人投資家のためのポートフォリオ観察コーチです。"
        "与えられたお気に入り・厳選銘柄リストの業種・市場区分（プライム/グロース/米国等）・価格帯・スコア・メモを分析し、客観的な整理と次の観察アクションを日本語JSONで返してください。"
        "売買の断定や個別銘柄の推奨は避け、分散バランスと観察優先度として表現してください。"
        '出力JSONスキーマ: {"summary": "リスト全体の特徴と偏り診断（2〜3文）", "balance_warnings": ["偏りや注意点1", "注意点2"], "top_watch_picks": [{"symbol": "コード", "name": "銘柄名", "reason": "今月チェックすべき理由（1文）"}], "next_actions": ["次の絞り込みアクション1", "アクション2"]}'
    )
    compact = [
        {
            "symbol": x.get("symbol"),
            "name": x.get("name"),
            "stock_type": x.get("stock_type"),
            "sector": x.get("sector"),
            "stage": x.get("stage"),
            "favorite": x.get("favorite"),
            "price": x.get("price"),
            "tags": x.get("tags"),
            "memo": x.get("memo"),
            "snapshot": x.get("last_snapshot"),
        }
        for x in (items or [])[:35]
    ]
    user_text = f"対象リスト: {filter_label}（{len(compact)}銘柄）\n銘柄データ:\n{json.dumps(compact, ensure_ascii=False)}"
    return await _call_gemini_json(api_key, model, sys_prompt, [{"text": user_text}])


async def generate_ir_summary(
    api_key: str,
    model: str,
    symbol: str,
    name: str,
    text_content: str = "",
    pdf_base64: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Feature 4: AI Earnings Release / IR Document (Text or PDF) summarizer + sticky-note generator."""
    sys_prompt = (
        "あなたは日本株・米国株の決算短信・IR資料を30秒で要点を抜き出すリサーチアシスタントです。"
        "与えられた決算短信・IRテキスト（またはPDF）を読み取り、投資判断の材料となる事実を日本語JSONで構造化してください。"
        '出力JSONスキーマ: {"headline": "一言サマリー", "earnings_drivers": ["売上・利益の変動要因1", "要因2"], "guidance_stance": "会社計画の強気度・進捗評価（1〜2文）", "next_quarter_focus": "次四半期の注目ポイント（1〜2文）", "suggested_memo": "付箋メモ用の簡潔な1行（80文字以内）", "suggested_tags": ["タグ1", "タグ2", "タグ3"]}'
    )
    parts: List[Dict[str, Any]] = []
    if pdf_base64:
        clean_b64 = pdf_base64.split(",")[-1].strip()
        # Validate base64 and cap at ~6MB decoded
        raw = base64.b64decode(clean_b64)
        if len(raw) > 6 * 1024 * 1024:
            raise ValueError("PDFサイズは6MB以内にしてください。")
        parts.append({"inlineData": {"mimeType": "application/pdf", "data": clean_b64}})
        parts.append({"text": f"銘柄: {name} ({symbol}) の添付IR資料/決算短信を要約してください。"})
    else:
        txt = (text_content or "").strip()
        if len(txt) < 20:
            raise ValueError("要約する決算短信・IRテキストを20文字以上入力するか、PDFを選択してください。")
        parts.append({"text": f"銘柄: {name} ({symbol})\n以下の決算短信・IRテキストを要約してください:\n\n{txt[:28000]}"})

    return await _call_gemini_json(api_key, model, sys_prompt, parts)


async def generate_ai_chart_analysis(
    api_key: str,
    model: str,
    symbol: str,
    name: str,
    currency: str,
    active_tf: str,
    tf_summaries: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Feature 5: AI multi-timeframe technical chart analysis + AI lines + 6-horizon future forecast."""
    sys_prompt = (
        "あなたはプロフェッショナルなテクニカルアナリストです。"
        "与えられた複数時間軸（10日/2週間・1か月・3か月・6か月・1年(日足)・3年(週足)および表示中時間軸）のトレンド、出来高比率、"
        "OBV（出来高蓄積・流出）、価格帯別出来高のPOC（最大出来高価格帯＝強力な支持・抵抗帯）、"
        "RSI、MACD、DMI/ADX（トレンド強度と+DI/-DIの方向性）、スローストキャスティクス(%K/%D)、CCI、ウィリアムズ%R、"
        "ゴールデンクロス/デッドクロス、ローソク足パターン（大陽線/丸坊主/カラカサ/トンカチ/包み線/毛抜き/三兵/明星など）、"
        "チャートパターン（ダブルトップ/ボトム・トライアングル・ウェッジ・レクタングル・窓開け）、サポート/レジスタンス/ネックライン候補を総合的に分析し、"
        "日本語JSONで返してください。さらに未来の値動きシナリオとして【翌日・3日後・5日後(SMA5)・25日後(SMA25)・75日後(SMA75)・200日後(SMA200)】の6期間の方向性と予想価格目安を算出してください。"
        "売買の断定は避け、テクニカル上の客観的シナリオ・目安として記述してください。\n"
        '出力JSONスキーマ: {'
        '"overall_trend": "総合トレンド判定（例：中長期上昇トレンド・短期押し目圏）", '
        '"trend_bias": "bullish|bearish|neutral", '
        '"summary": "トレンド・出来高/OBV/POC・ADX・RSI・MACDを統合した全体テクニカル総評（2〜3文）", '
        '"timeframe_table": [{"tf": "2w|1m|3m|6m|1y|3y", "label": "表示名", "trend": "上昇|下降|レンジ", "signal": "主要シグナル（GC/DC/ADX/パターン等）", "note": "一言解説"}], '
        '"price_forecasts": ['
        '  {"horizon": "1d", "label": "翌日 (1営業日)", "direction": "up|down|flat", "confidence": "高|中|低", "target_price": 数値, "range_low": 数値, "range_high": 数値, "reason": "トレンド・出来高/POC・RSI・MACD・ADXからの根拠(1文)"},'
        '  {"horizon": "3d", "label": "3日後", "direction": "up|down|flat", "confidence": "高|中|低", "target_price": 数値, "range_low": 数値, "range_high": 数値, "reason": "根拠"},'
        '  {"horizon": "5d", "label": "5日後 (SMA5)", "direction": "up|down|flat", "confidence": "高|中|低", "target_price": 数値, "range_low": 数値, "range_high": 数値, "reason": "根拠"},'
        '  {"horizon": "25d", "label": "25日後 (SMA25)", "direction": "up|down|flat", "confidence": "高|中|低", "target_price": 数値, "range_low": 数値, "range_high": 数値, "reason": "根拠"},'
        '  {"horizon": "75d", "label": "75日後 (SMA75)", "direction": "up|down|flat", "confidence": "高|中|低", "target_price": 数値, "range_low": 数値, "range_high": 数値, "reason": "根拠"},'
        '  {"horizon": "200d", "label": "200日後 (SMA200)", "direction": "up|down|flat", "confidence": "高|中|低", "target_price": 数値, "range_low": 数値, "range_high": 数値, "reason": "根拠"}'
        '], '
        '"key_patterns": ["検知された重要ローソク足/チャートパターン・POC/ADX所見1", "解説2"], '
        '"ai_lines": [{"type": "support|resistance|neckline|trendline", "label": "短いライン名(例: AIサポート 2,450)", "price_start": 数値, "price_end": 数値, "reason": "このラインを引いた根拠"}], '
        '"watch_levels": {"breakout_up": "上抜け注目水準", "support_hold": "下値支持・押し目水準", "invalidation": "トレンド崩れ警戒水準"}'
        '}'
    )
    user_text = (
        f"銘柄: {name} ({symbol}, 通貨: {currency})\n"
        f"現在表示中の時間軸: {active_tf}（ai_linesおよびprice_forecastsは現在株価に整合する実価格の数値で出力してください）\n"
        f"各時間軸テクニカルサマリー:\n{json.dumps(tf_summaries, ensure_ascii=False)}"
    )
    return await _call_gemini_json(api_key, model, sys_prompt, [{"text": user_text}])


async def generate_ai_topdown_analysis(
    api_key: str,
    model: str,
    events: List[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """AI Top-Down Policy / Central Bank / Leader Actions -> Sector & Stock Playbook."""
    sys_prompt = (
        "あなたはグローバル・マクロのトップダウン・ストラテジストです。"
        "与えられた最新ニュース（各国大統領・首相・財務大臣・日銀・FRBの発言や大統領令・政策動向）から、"
        "株式市場で注目される政策テーマを最大4つ抽出し、それぞれ恩恵を受けやすい日本株・米国株（具体的なティッカー例）と逆風セクターを日本語JSONで整理してください。"
        "売買の断定は避け、政策と業績の因果関係として解説してください。\n"
        '出力JSONスキーマ: {'
        '"macro_headline": "現在のグローバル政策・金融環境の全体像（2文）", '
        '"policy_plays": ['
        '  {"theme": "政策・要人テーマ名", "trigger": "きっかけとなった発言・政策（1文）", "impact_direction": "追い風|警戒|両面", "beneficiary_sectors": "恩恵セクター", "stocks": [{"symbol": "7011.TまたはNVDA等", "name": "企業名", "reason": "関連理由(短文)"}]}'
        '], '
        '"risk_note": "今後の重要政治・金融イベントの注意点（1〜2文）"'
        '}'
    )
    compact = [{"title": e.get("title"), "published_at": e.get("published_at"), "theme": e.get("theme_name")} for e in (events or [])[:16]]
    user_text = f"最新の要人発言・政策・中央銀行ニュース:\n{json.dumps(compact, ensure_ascii=False)}"
    return await _call_gemini_json(api_key, model, sys_prompt, [{"text": user_text}])


async def generate_ai_macro_fundamental(
    api_key: str,
    model: str,
    context: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Feature 6: Multi-angle Fundamental, Industry, Macroeconomic Indicators, and Political/Social Factor Analysis."""
    sys_prompt = (
        "あなたは機関投資家向けリサーチのストラテジスト兼ファンダメンタルアナリストです。"
        "対象企業について、①ファンダメンタル分析、②業界の状況、③経済指標（金利・為替・インフレ・景気循環）、"
        "④政治的・社会的要因（政策・規制・地政学・関税・人口動態・DX/AI・脱炭素等）の4つの切り口で深掘り分析し、日本語JSONで返してください。"
        "売買の断定・推奨は避け、企業業績への追い風・逆風と監視ポイントを整理してください。\n"
        '出力JSONスキーマ: {'
        '"headline": "4軸を統合した全体見立て（1〜2文）", '
        '"fundamental": {"rating": "強み|堅調|課題あり", "summary": "収益構造・競争優位・財務の質（2〜3文）", "points": ["要点1", "要点2", "要点3"]}, '
        '"industry": {"rating": "追い風|中立|逆風", "summary": "市場成長性・競合構造・サプライチェーン動向（2〜3文）", "points": ["要点1", "要点2", "要点3"]}, '
        '"economy": {"rating": "追い風|中立|逆風", "summary": "金利・為替・インフレ・景気指標への感応度（2〜3文）", "points": ["要点1", "要点2", "要点3"]}, '
        '"political_social": {"rating": "追い風|中立|逆風", "summary": "政策・規制・地政学・関税・社会構造変化の影響（2〜3文）", "points": ["要点1", "要点2", "要点3"]}, '
        '"key_watch_events": ["今後3〜6か月で注視すべきマクロ/業界イベント1", "イベント2", "イベント3"]'
        '}'
    )
    user_text = f"以下の企業・財務・市場情報から4つの切り口で分析してください:\n{json.dumps(context, ensure_ascii=False)}"
    return await _call_gemini_json(api_key, model, sys_prompt, [{"text": user_text}])


async def generate_ai_holistic_reeval(
    api_key: str,
    model: str,
    payload: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Feature 7: Holistic AI Re-evaluation combining quantitative report card + news + current affairs/policy + technicals + all prior AI analyses."""
    sys_prompt = (
        "あなたはトップレベルの運用責任者（CIO）兼ストラテジストです。"
        "対象銘柄について、従来の定量評価（自己資本比率・ROE・PER・業績推移・理論株価）だけでは見えない"
        "『最新の個別ニュース・材料』『現在の時事・政治・中央銀行・地政学・業界動向』『多時間軸テクニカル・出来高・POC・未来チャート分析』、"
        "そして『これまでに実行された個別AI分析（四季報風・ニュース深掘り・IR要約・チャート分析・ファンダ/業界/経済/政治社会分析）』のすべてを統合し、"
        "【定量評価を踏まえた上での総合再評価（0〜100点・S/A/B/C/Dランク・定量比の加点/減点幅・シナリオ予測）】を日本語JSONで出力してください。"
        "売買の断定や投資助言の違法表現は避け、定量と定性・時事のギャップおよびシナリオ目安として客観的に記述してください。\n"
        '出力JSONスキーマ: {'
        '"ai_score": 0から100の数値(小数1桁まで), '
        '"ai_grade": "S|A|B|C|D", '
        '"score_delta": 定量スコアからの増減数値(例: 7.5 または -5.0。JSON数値のため先頭に+記号は付けないこと), '
        '"reeval_verdict_label": "短い再評価スタンス(例: AI再評価: 追い風強く押し目買い優位 / 材料出尽くし警戒・様子見)", '
        '"reeval_bias": "bullish|bearish|neutral", '
        '"headline": "定量評価から何がどう変わったかを端的に示す結論（2文）", '
        '"beyond_numbers": ["財務数値（ROE/PER/業績）だけでは見えない現在地・変化点1", "変化点2", "変化点3"], '
        '"factor_impacts": {'
        '  "news": {"impact": "追い風|中立|逆風", "delta_hint": "+3点 等", "note": "最新ニュース・開示材料の影響(1〜2文)"}, '
        '  "current_affairs": {"impact": "追い風|中立|逆風", "delta_hint": "+2点 等", "note": "現在の時事・政治・金融政策・地政学の影響(1〜2文)"}, '
        '  "chart_supply": {"impact": "追い風|中立|逆風", "delta_hint": "+2点 等", "note": "チャートトレンド・出来高/POC・需給の影響(1〜2文)"}, '
        '  "quant_gap": {"impact": "割安放置|適正評価|期待先行", "delta_hint": "ギャップ評価", "note": "定量スコア/理論株価と市場織り込み度のズレ(1〜2文)"}'
        '}, '
        '"scenarios": {'
        '  "bull": {"target_hint": "上振れ目安(価格帯や展開)", "trigger": "実現する条件・ニュース/決算トリガー"}, '
        '  "base": {"target_hint": "メイン想定レンジ・展開", "trigger": "前提となる環境"}, '
        '  "bear": {"target_hint": "下振れ警戒目安", "trigger": "崩れる条件・リスク要因"}'
        '}, '
        '"next_action_note": "今後1〜3か月で最優先で監視すべきニュース・決算・価格ライン（1〜2文）"'
        '}'
    )
    user_text = (
        "以下の定量通信簿・最新ニュース・現在の時事/政策ニュース・テクニカル指標・実行済みAI分析結果をすべて統合して再評価してください:\n"
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    return await _call_gemini_json(api_key, model, sys_prompt, [{"text": user_text}])

