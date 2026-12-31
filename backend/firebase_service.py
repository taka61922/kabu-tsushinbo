"""Firebase Auth token verification, email allowlist RBAC, and per-user Firestore persistence."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Header, HTTPException

from .config import (
    BASE_DIR,
    DEFAULT_SETTINGS,
    DEFAULT_WATCHLIST,
    _deep_merge,
    load_settings as load_local_settings,
    load_watchlist as load_local_watchlist,
    mask_secret,
    save_settings as save_local_settings,
    save_watchlist as save_local_watchlist,
)

FIREBASE_CONFIG_PATH = BASE_DIR / "firebase-applet-config.json"
DEFAULT_ADMIN_EMAIL = "taka61922@gmail.com"
EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")

_FIREBASE_APP = None
_FIRESTORE_CLIENT = None


@dataclass
class AuthUser:
    uid: str
    email: str
    name: str
    picture: str
    is_admin: bool
    is_allowed: bool


def get_admin_email() -> str:
    return os.environ.get("ADMIN_EMAIL", DEFAULT_ADMIN_EMAIL).strip().lower()


def load_firebase_web_config() -> Optional[Dict[str, Any]]:
    if not FIREBASE_CONFIG_PATH.exists():
        return None
    try:
        return json.loads(FIREBASE_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def is_auth_required() -> bool:
    """Fail-closed on Cloud Run or whenever Firebase config is present, unless LOCAL_DEV_NO_AUTH=1."""
    if os.environ.get("LOCAL_DEV_NO_AUTH", "").strip().lower() in ("1", "true", "yes"):
        return False
    if os.environ.get("K_SERVICE"):
        return True
    if os.environ.get("AUTH_REQUIRED", "").strip().lower() in ("1", "true", "yes"):
        return True
    return FIREBASE_CONFIG_PATH.exists()


def _init_firebase():
    global _FIREBASE_APP, _FIRESTORE_CLIENT
    if _FIREBASE_APP is not None and _FIRESTORE_CLIENT is not None:
        return _FIREBASE_APP, _FIRESTORE_CLIENT

    cfg = load_firebase_web_config() or {}
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT") or cfg.get("projectId")
    database_id = os.environ.get("FIRESTORE_DATABASE_ID") or cfg.get("firestoreDatabaseId") or "kabu-tsushinbo-db"

    import firebase_admin
    from google.cloud import firestore

    if not firebase_admin._apps:
        _FIREBASE_APP = firebase_admin.initialize_app(options={"projectId": project_id} if project_id else None)
    else:
        _FIREBASE_APP = firebase_admin.get_app()

    _FIRESTORE_CLIENT = firestore.Client(project=project_id, database=database_id)
    return _FIREBASE_APP, _FIRESTORE_CLIENT


def _get_firestore():
    _, db = _init_firebase()
    return db


def verify_token_only(authorization: Optional[str]) -> AuthUser:
    """Verify Firebase ID token and check allowlist membership without raising 403 for unapproved users."""
    if not is_auth_required():
        return AuthUser(
            uid="local-dev",
            email=get_admin_email(),
            name="ローカル開発モード",
            picture="",
            is_admin=True,
            is_allowed=True,
        )

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Googleアカウントでのログインが必要です。")

    id_token = authorization[7:].strip()
    if not id_token:
        raise HTTPException(status_code=401, detail="認証トークンが空です。")

    try:
        _init_firebase()
        from firebase_admin import auth as fb_auth

        decoded = fb_auth.verify_id_token(id_token)
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"認証トークンが無効または期限切れです: {exc}") from exc

    uid = str(decoded.get("uid") or decoded.get("sub") or "")
    email = str(decoded.get("email") or "").strip().lower()
    email_verified = bool(decoded.get("email_verified", False))
    name = str(decoded.get("name") or email or "ユーザー")
    picture = str(decoded.get("picture") or "")

    if not uid or not email or not email_verified:
        raise HTTPException(status_code=403, detail="メールアドレス確認済みのGoogleアカウントでログインしてください。")

    admin_email = get_admin_email()
    is_admin = email == admin_email
    is_allowed = is_admin

    if not is_allowed:
        try:
            db = _get_firestore()
            doc = db.collection("allowed_users").document(email).get()
            is_allowed = bool(doc.exists)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"利用許可の確認に失敗しました: {exc}") from exc

    return AuthUser(
        uid=uid,
        email=email,
        name=name,
        picture=picture,
        is_admin=is_admin,
        is_allowed=is_allowed,
    )


async def get_current_user_allow_unapproved(authorization: Optional[str] = Header(default=None)) -> AuthUser:
    return verify_token_only(authorization)


async def require_allowed_user(authorization: Optional[str] = Header(default=None)) -> AuthUser:
    user = verify_token_only(authorization)
    if not user.is_allowed:
        raise HTTPException(
            status_code=403,
            detail=f"アカウント「{user.email}」は利用許可リストに登録されていません。管理者に登録を依頼してください。",
        )
    return user


async def require_admin_user(authorization: Optional[str] = Header(default=None)) -> AuthUser:
    user = verify_token_only(authorization)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="管理者権限が必要です。")
    return user


# ---------------- Per-User Settings & Watchlist Storage ----------------


def mask_user_settings(settings_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of settings with external API secrets masked for frontend display."""
    s = _deep_merge(DEFAULT_SETTINGS, settings_dict or {})
    ds = dict(s.get("data_sources", {}))
    secret_fields = [
        "jquants_api_key",
        "jquants_refresh_token",
        "jquants_password",
        "edinet_api_key",
        "finnhub_api_key",
        "alpha_vantage_api_key",
        "gemini_api_key",
    ]
    configured_flags = {}
    for f in secret_fields:
        raw = ds.get(f, "")
        configured_flags[f"{f}_set"] = bool(raw)
        ds[f] = mask_secret(raw) if raw else ""
    s["data_sources"] = ds
    s["data_source_status"] = configured_flags
    return s


def load_user_settings(user: AuthUser) -> Dict[str, Any]:
    if not is_auth_required():
        return load_local_settings()
    try:
        db = _get_firestore()
        doc = db.collection("user_configs").document(user.uid).get()
        if doc.exists:
            data = doc.to_dict() or {}
            saved = data.get("settings")
            if isinstance(saved, dict):
                return _deep_merge(DEFAULT_SETTINGS, saved)
    except Exception:
        pass
    return _deep_merge(DEFAULT_SETTINGS, {})


def save_user_settings(user: AuthUser, patch: Dict[str, Any]) -> Dict[str, Any]:
    if not is_auth_required():
        return save_local_settings(patch)

    from google.cloud import firestore

    db = _get_firestore()
    ref = db.collection("user_configs").document(user.uid)
    doc = ref.get()
    existing_data = doc.to_dict() if doc.exists else {}
    current_settings = _deep_merge(DEFAULT_SETTINGS, existing_data.get("settings") or {})
    merged_settings = _deep_merge(current_settings, patch)
    watchlist = existing_data.get("watchlist")
    if not isinstance(watchlist, list):
        watchlist = list(DEFAULT_WATCHLIST)

    ref.set(
        {
            "ownerId": user.uid,
            "settings": merged_settings,
            "watchlist": watchlist[:100],
            "ai_usage": existing_data.get("ai_usage") or {},
            "updatedAt": firestore.SERVER_TIMESTAMP,
        }
    )
    return merged_settings


def reset_user_settings(user: AuthUser) -> Dict[str, Any]:
    current = load_user_settings(user)
    reset_data = _deep_merge(DEFAULT_SETTINGS, {})
    reset_data["data_sources"] = current.get("data_sources", DEFAULT_SETTINGS["data_sources"])
    if not is_auth_required():
        return save_local_settings(reset_data)

    from google.cloud import firestore

    db = _get_firestore()
    ref = db.collection("user_configs").document(user.uid)
    doc = ref.get()
    existing_data = doc.to_dict() if doc.exists else {}
    watchlist = existing_data.get("watchlist")
    if not isinstance(watchlist, list):
        watchlist = list(DEFAULT_WATCHLIST)
    ref.set(
        {
            "ownerId": user.uid,
            "settings": reset_data,
            "watchlist": watchlist[:100],
            "ai_usage": existing_data.get("ai_usage") or {},
            "updatedAt": firestore.SERVER_TIMESTAMP,
        }
    )
    return reset_data


def load_user_watchlist(user: AuthUser) -> List[Dict[str, str]]:
    if not is_auth_required():
        return load_local_watchlist()
    try:
        db = _get_firestore()
        doc = db.collection("user_configs").document(user.uid).get()
        if doc.exists:
            data = doc.to_dict() or {}
            wl = data.get("watchlist")
            if isinstance(wl, list):
                return wl
    except Exception:
        pass
    return list(DEFAULT_WATCHLIST)


def save_user_watchlist(user: AuthUser, items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    clean_items = items[:100]
    if not is_auth_required():
        return save_local_watchlist(clean_items)

    from google.cloud import firestore

    db = _get_firestore()
    ref = db.collection("user_configs").document(user.uid)
    doc = ref.get()
    existing_data = doc.to_dict() if doc.exists else {}
    current_settings = _deep_merge(DEFAULT_SETTINGS, existing_data.get("settings") or {})
    ref.set(
        {
            "ownerId": user.uid,
            "settings": current_settings,
            "watchlist": clean_items,
            "ai_usage": existing_data.get("ai_usage") or {},
            "updatedAt": firestore.SERVER_TIMESTAMP,
        }
    )
    return clean_items


def load_user_ai_usage(user: AuthUser) -> Dict[str, Any]:
    from .gemini_service import empty_usage_record, load_local_ai_usage

    if not is_auth_required():
        return load_local_ai_usage()
    try:
        db = _get_firestore()
        doc = db.collection("user_configs").document(user.uid).get()
        if doc.exists:
            data = doc.to_dict() or {}
            u = data.get("ai_usage")
            if isinstance(u, dict) and u:
                base = empty_usage_record()
                base.update(u)
                return base
    except Exception:
        pass
    return empty_usage_record()


def record_user_ai_usage(
    user: AuthUser,
    *,
    feature: str,
    symbol: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
) -> Dict[str, Any]:
    from .gemini_service import merge_usage_record, save_local_ai_usage

    current = load_user_ai_usage(user)
    updated = merge_usage_record(
        current,
        feature=feature,
        symbol=symbol,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )
    if not is_auth_required():
        return save_local_ai_usage(updated)

    from google.cloud import firestore

    db = _get_firestore()
    ref = db.collection("user_configs").document(user.uid)
    doc = ref.get()
    existing_data = doc.to_dict() if doc.exists else {}
    current_settings = _deep_merge(DEFAULT_SETTINGS, existing_data.get("settings") or {})
    watchlist = existing_data.get("watchlist")
    if not isinstance(watchlist, list):
        watchlist = list(DEFAULT_WATCHLIST)
    ref.set(
        {
            "ownerId": user.uid,
            "settings": current_settings,
            "watchlist": watchlist[:100],
            "ai_usage": updated,
            "updatedAt": firestore.SERVER_TIMESTAMP,
        }
    )
    return updated


def reset_user_ai_usage(user: AuthUser) -> Dict[str, Any]:
    from .gemini_service import empty_usage_record, save_local_ai_usage

    fresh = empty_usage_record()
    if not is_auth_required():
        return save_local_ai_usage(fresh)

    from google.cloud import firestore

    db = _get_firestore()
    ref = db.collection("user_configs").document(user.uid)
    doc = ref.get()
    existing_data = doc.to_dict() if doc.exists else {}
    current_settings = _deep_merge(DEFAULT_SETTINGS, existing_data.get("settings") or {})
    watchlist = existing_data.get("watchlist")
    if not isinstance(watchlist, list):
        watchlist = list(DEFAULT_WATCHLIST)
    ref.set(
        {
            "ownerId": user.uid,
            "settings": current_settings,
            "watchlist": watchlist[:100],
            "ai_usage": fresh,
            "updatedAt": firestore.SERVER_TIMESTAMP,
        }
    )
    return fresh


# ---------------- Admin Allowlist Management ----------------


def list_allowed_users() -> List[Dict[str, Any]]:
    admin_email = get_admin_email()
    out: List[Dict[str, Any]] = [
        {
            "email": admin_email,
            "role": "admin",
            "note": "管理者（初期登録・削除不可）",
            "added_by_email": admin_email,
            "created_at": "",
            "locked": True,
        }
    ]
    if not is_auth_required():
        return out

    db = _get_firestore()
    docs = db.collection("allowed_users").stream()
    for doc in docs:
        d = doc.to_dict() or {}
        em = str(d.get("email") or doc.id).strip().lower()
        if em == admin_email:
            continue
        ts = d.get("createdAt")
        ts_str = ts.strftime("%Y-%m-%d %H:%M") if hasattr(ts, "strftime") else str(ts or "")
        out.append(
            {
                "email": em,
                "role": str(d.get("role") or "member"),
                "note": str(d.get("note") or ""),
                "added_by_email": str(d.get("addedByEmail") or ""),
                "created_at": ts_str,
                "locked": False,
            }
        )
    return out


def add_allowed_user(email: str, note: str, admin_user: AuthUser) -> List[Dict[str, Any]]:
    em = email.strip().lower()
    if not em or len(em) > 320 or not EMAIL_REGEX.match(em):
        raise HTTPException(status_code=400, detail="有効なメールアドレスを入力してください。")
    clean_note = (note or "").strip()[:120]
    if em == get_admin_email():
        return list_allowed_users()
    if not is_auth_required():
        return list_allowed_users()

    from google.cloud import firestore

    db = _get_firestore()
    db.collection("allowed_users").document(em).set(
        {
            "email": em,
            "role": "member",
            "note": clean_note,
            "addedByUid": admin_user.uid,
            "addedByEmail": admin_user.email,
            "createdAt": firestore.SERVER_TIMESTAMP,
        }
    )
    return list_allowed_users()


def remove_allowed_user(email: str) -> List[Dict[str, Any]]:
    em = email.strip().lower()
    if em == get_admin_email():
        raise HTTPException(status_code=400, detail="管理者自身のメールアドレスは削除できません。")
    if not is_auth_required():
        return list_allowed_users()

    db = _get_firestore()
    db.collection("allowed_users").document(em).delete()
    return list_allowed_users()
