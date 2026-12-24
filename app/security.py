import hashlib, hmac, json
from urllib.parse import parse_qsl
from fastapi import Header, HTTPException
from .config import get_settings
from . import database

def validate_telegram_init_data(init_data: str) -> dict:
    settings = get_settings()
    if settings.dev_mode:
        return {"user": {"id": next(iter(settings.allowed_ids), 0), "first_name": "Developer"}}
    if not settings.telegram_bot_token or not init_data:
        raise HTTPException(status_code=401, detail="Telegram initData is required")
    values = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = values.pop("hash", "")
    if not received_hash:
        raise HTTPException(status_code=401, detail="Invalid Telegram signature")
    secret = hmac.new(b"WebAppData", settings.telegram_bot_token.encode(), hashlib.sha256).digest()
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
    expected = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        raise HTTPException(status_code=401, detail="Telegram signature mismatch")
    try:
        user = json.loads(values.get("user", "{}"))
    except json.JSONDecodeError:
        raise HTTPException(status_code=401, detail="Invalid Telegram user")
    return {"user": user}

async def current_user(x_telegram_init_data: str = Header(default="")) -> dict:
    payload = validate_telegram_init_data(x_telegram_init_data)
    user = payload.get("user") or {}
    user_id = int(user.get("id", 0))
    allowed = get_settings().allowed_ids
    if allowed and user_id not in allowed:
        raise HTTPException(status_code=403, detail="This Telegram account is not allowed")
    if not user_id:
        raise HTTPException(status_code=401, detail="Telegram user ID missing")
    if not await database.claim_access_slot(user_id):
        raise HTTPException(status_code=403, detail="NEXUS is currently limited to two Telegram accounts")
    return {"id": user_id, "username": user.get("username")}
