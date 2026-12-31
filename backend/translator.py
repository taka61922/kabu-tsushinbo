"""Lightweight cached English-to-Japanese headline translator (zero API key, batched)."""
from __future__ import annotations

import re
from typing import Dict, List

import httpx

_JA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
_TRANS_CACHE: Dict[str, str] = {}
_MAX_CACHE = 1500


def has_japanese(text: str) -> bool:
    return bool(_JA_RE.search(text or ""))


async def translate_titles_to_ja(titles: List[str]) -> List[str]:
    """Translate non-Japanese headlines to Japanese in a single fast batched request (cached)."""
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

    # Translate in small batches joined by newline (fast & reliable)
    batch_size = 12
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            for start in range(0, len(to_translate_txt), batch_size):
                chunk = to_translate_txt[start : start + batch_size]
                idx_chunk = to_translate_idx[start : start + batch_size]
                joined = "\n".join(c.replace("\n", " ") for c in chunk)
                resp = await client.get(
                    "https://translate.googleapis.com/translate_a/single",
                    params={"client": "gtx", "sl": "auto", "tl": "ja", "dt": "t", "q": joined},
                )
                if resp.status_code != 200:
                    continue
                data = resp.json()
                translated_full = "".join(
                    seg[0] for seg in (data[0] or []) if isinstance(seg, list) and seg and isinstance(seg[0], str)
                )
                lines = [ln.strip() for ln in translated_full.split("\n")]
                if len(lines) == len(chunk):
                    for k, ja in enumerate(lines):
                        if ja:
                            if len(_TRANS_CACHE) > _MAX_CACHE:
                                _TRANS_CACHE.clear()
                            _TRANS_CACHE[chunk[k]] = ja
                            out[idx_chunk[k]] = ja
                else:
                    # Fallback: translate individually if line count mismatched
                    for k, raw_t in enumerate(chunk):
                        r2 = await client.get(
                            "https://translate.googleapis.com/translate_a/single",
                            params={"client": "gtx", "sl": "auto", "tl": "ja", "dt": "t", "q": raw_t},
                        )
                        if r2.status_code == 200:
                            d2 = r2.json()
                            ja = "".join(
                                seg[0] for seg in (d2[0] or []) if isinstance(seg, list) and seg and isinstance(seg[0], str)
                            ).strip()
                            if ja:
                                _TRANS_CACHE[raw_t] = ja
                                out[idx_chunk[k]] = ja
    except Exception:
        pass

    return out
