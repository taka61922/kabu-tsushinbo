"""Resilient cached English-to-Japanese headline translator (zero API key, 3-tier fallback)."""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Dict, List, Optional

import httpx

logger = logging.getLogger("kabu-tsushinbo.translator")

_JA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
_TRANS_CACHE: Dict[str, str] = {}
_MAX_CACHE = 2000

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}


def has_japanese(text: str) -> bool:
    return bool(_JA_RE.search(text or ""))


async def _tier1_google_gtx_batch(client: httpx.AsyncClient, chunk: List[str]) -> Optional[List[str]]:
    """Tier 1: translate.googleapis.com POST form (handles long batches cleanly)."""
    try:
        joined = "\n".join(c.replace("\n", " ") for c in chunk)
        resp = await client.post(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "ja", "dt": "t"},
            data={"q": joined},
        )
        if resp.status_code != 200:
            logger.warning("Translator Tier1 HTTP %s", resp.status_code)
            return None
        data = resp.json()
        full = "".join(
            seg[0] for seg in (data[0] or []) if isinstance(seg, list) and seg and isinstance(seg[0], str)
        )
        lines = [ln.strip() for ln in full.split("\n")]
        if len(lines) == len(chunk) and all(lines):
            return lines
        return None
    except Exception as exc:
        logger.warning("Translator Tier1 error: %s", exc)
        return None


async def _tier2_clients5_single(client: httpx.AsyncClient, text: str) -> Optional[str]:
    """Tier 2: clients5.google.com/translate_a/t (Chrome extension endpoint)."""
    try:
        resp = await client.get(
            "https://clients5.google.com/translate_a/t",
            params={"client": "dict-chrome-ex", "sl": "auto", "tl": "ja", "q": text},
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        if isinstance(data, list) and data:
            if isinstance(data[0], list) and data[0] and isinstance(data[0][0], str):
                return data[0][0].strip()
            if isinstance(data[0], str):
                return data[0].strip()
        return None
    except Exception:
        return None


async def _tier3_mymemory_single(client: httpx.AsyncClient, text: str) -> Optional[str]:
    """Tier 3: api.mymemory.translated.net (independent free translation API)."""
    try:
        resp = await client.get(
            "https://api.mymemory.translated.net/get",
            params={"q": text[:450], "langpair": "en|ja"},
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        ja = ((data.get("responseData") or {}).get("translatedText") or "").strip()
        if ja and has_japanese(ja):
            return ja
        return None
    except Exception:
        return None


async def _translate_one_fallback(client: httpx.AsyncClient, text: str) -> Optional[str]:
    ja = await _tier2_clients5_single(client, text)
    if ja and has_japanese(ja):
        return ja
    return await _tier3_mymemory_single(client, text)


async def translate_titles_to_ja(titles: List[str]) -> List[str]:
    """Translate non-Japanese headlines to Japanese with 3-tier resilient fallback (cached)."""
    if not titles:
        return []
    out = list(titles)
    to_translate_idx: List[int] = []
    to_translate_txt: List[str] = []

    for i, t in enumerate(titles):
        clean = (t or "").strip()
        if not clean or has_japanese(clean):
            continue
        if clean in _TRANS_CACHE:
            out[i] = _TRANS_CACHE[clean]
        else:
            to_translate_idx.append(i)
            to_translate_txt.append(clean)

    if not to_translate_txt:
        return out

    batch_size = 6
    try:
        async with httpx.AsyncClient(headers=_HEADERS, timeout=10.0, follow_redirects=True) as client:
            for start in range(0, len(to_translate_txt), batch_size):
                chunk = to_translate_txt[start : start + batch_size]
                idx_chunk = to_translate_idx[start : start + batch_size]

                lines = await _tier1_google_gtx_batch(client, chunk)
                if lines:
                    for k, ja in enumerate(lines):
                        if ja and has_japanese(ja):
                            if len(_TRANS_CACHE) > _MAX_CACHE:
                                _TRANS_CACHE.clear()
                            _TRANS_CACHE[chunk[k]] = ja
                            out[idx_chunk[k]] = ja
                    continue

                # Parallel Tier 2 -> Tier 3 fallback for this small chunk
                fb_results = await asyncio.gather(
                    *[_translate_one_fallback(client, raw_t) for raw_t in chunk],
                    return_exceptions=True,
                )
                for k, ja in enumerate(fb_results):
                    if isinstance(ja, str) and ja and has_japanese(ja):
                        if len(_TRANS_CACHE) > _MAX_CACHE:
                            _TRANS_CACHE.clear()
                        _TRANS_CACHE[chunk[k]] = ja
                        out[idx_chunk[k]] = ja
    except Exception as exc:
        logger.warning("translate_titles_to_ja unexpected error: %s", exc)

    return out
