import hashlib, hmac, json
from urllib.parse import parse_qsl
from fastapi import Depends, Header, HTTPException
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
    settings = get_settings()
    payload = validate_telegram_init_data(x_telegram_init_data)
    user = payload.get("user") or {}
    user_id = int(user.get("id", 0))
    if not user_id:
        raise HTTPException(status_code=401, detail="Telegram user ID missing")

    is_admin = bool(settings.admin_telegram_id and user_id == settings.admin_telegram_id)
    if not is_admin:
        if settings.allowed_ids and user_id not in settings.allowed_ids:
            raise HTTPException(status_code=403, detail="This Telegram account is not allowed")
        if database.ready():
            state = await database.get_maintenance_state()
            if state.get("enabled"):
                raise HTTPException(
                    status_code=503,
                    detail=state.get("message") or "NEXUS находится на техническом обслуживании. Попробуйте позднее.",
                )
        if not await database.claim_access_slot(user_id):
            raise HTTPException(status_code=403, detail="NEXUS is currently limited to two Telegram accounts")
    return {"id": user_id, "username": user.get("username")}


async def codex_user(user: dict = Depends(current_user)) -> dict:
    """Allow the configured NEXUS admin to bypass Codex bans; enforce bans for everyone else."""
    settings = get_settings()
    if settings.admin_telegram_id and int(user["id"]) == settings.admin_telegram_id:
        return user
    if not database.ready():
        raise HTTPException(status_code=503, detail="База ограничений Codex временно недоступна.")
    state = await database.get_codex_ban(int(user["id"]))
    if state["banned"]:
        if state["permanent"]:
            message = "Доступ к Codex заблокирован навсегда за повторное нарушение правил."
        else:
            message = "Доступ к Codex временно заблокирован до " + str(state["banned_until"]) + "."
        raise HTTPException(
            status_code=403,
            detail={
                "code": "CODEX_BANNED",
                "message": message,
                "ban": state,
            },
        )
    return user
