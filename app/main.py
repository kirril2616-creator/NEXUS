import asyncio
import hashlib
import logging
import os
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, Update, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from fastapi import FastAPI, Header, HTTPException, Request, Depends

from .agent import ask_nexus
from .codex import ask_codex
from . import database
from .config import get_settings
from .security import current_user

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("nexus")

settings = get_settings()
dp = Dispatcher()
bot: Bot | None = None
chat_history: dict[object, list[dict[str, str]]] = {}

def allowed(message: Message) -> bool:
    return not settings.allowed_ids or (
        message.from_user is not None and message.from_user.id in settings.allowed_ids
    )

async def send_long_message(message: Message, text: str) -> None:
    for start in range(0, len(text), 4000):
        await message.answer(text[start:start + 4000])

@dp.message(CommandStart())
async def start_handler(message: Message):
    if not allowed(message):
        await message.answer("Доступ к NEXUS для этого аккаунта не открыт.")
        return
    public_url = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
    if public_url:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✦ Открыть NEXUS", web_app=WebAppInfo(url=public_url))
        ]])
        await message.answer(
            "Добро пожаловать в NEXUS AI.\n\nТвоё пространство для общения с AI, задач и заметок.",
            reply_markup=keyboard,
        )
    else:
        await message.answer("NEXUS запущен, но адрес Mini App пока не настроен.")

@dp.message(Command("reset"))
async def reset_handler(message: Message):
    if not allowed(message):
        await message.answer("Доступ к NEXUS для этого аккаунта не открыт.")
        return
    if message.from_user:
        chat_history.pop(message.from_user.id, None)
    await message.answer("История диалога очищена. Начинаем с чистого листа.")

@dp.message(F.text)
async def chat_handler(message: Message):
    if not allowed(message):
        await message.answer("Доступ к NEXUS для этого аккаунта не открыт.")
        return
    if not message.from_user or not message.text:
        return
    if not settings.gemini_api_key:
        await message.answer("Gemini для обычного AI-чата не подключён. Раздел Codex работает отдельно.")
        return

    user_id = message.from_user.id
    history = chat_history.setdefault(user_id, [])
    history.append({"role": "user", "text": message.text})
    history[:] = history[-20:]

    await message.bot.send_chat_action(message.chat.id, "typing")
    conversation = "\n".join(
        f"{'Пользователь' if item['role'] == 'user' else 'NEXUS'}: {item['text']}"
        for item in history
    )
    try:
        answer = await asyncio.to_thread(
            ask_nexus,
            conversation,
            {"telegram_id": user_id, "mode": "обычный диалог"},
        )
        history.append({"role": "assistant", "text": answer})
        history[:] = history[-20:]
        await send_long_message(message, answer)
    except Exception:
        logger.exception("NEXUS Gemini request failed")
        if history and history[-1]["role"] == "user":
            history.pop()
        await message.answer("Не получилось получить ответ от NEXUS AI. Попробуй ещё раз чуть позже.")

@asynccontextmanager
async def lifespan(app: FastAPI):
    global bot
    if settings.database_url:
        await database.connect(settings.database_url)
        logger.info("PostgreSQL chat history connected")
    else:
        logger.warning("DATABASE_URL is missing; persistent chat history is disabled")
    if settings.telegram_bot_token:
        bot = Bot(settings.telegram_bot_token)
        public_url = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
        if public_url:
            secret = hashlib.sha256(settings.telegram_bot_token.encode()).hexdigest()
            await bot.set_webhook(
                url=f"{public_url}/telegram/webhook",
                secret_token=secret,
                allowed_updates=dp.resolve_used_update_types(),
                drop_pending_updates=True,
            )
            logger.info("Telegram webhook configured")
        else:
            logger.warning("RENDER_EXTERNAL_URL is missing; Telegram webhook was not configured")
    else:
        logger.warning("TELEGRAM_BOT_TOKEN is missing; Telegram bot is disabled")
    yield
    if bot:
        await bot.delete_webhook()
        await bot.session.close()
        bot = None
    await database.close()

app = FastAPI(title="NEXUS AI", version="1.0.0", lifespan=lifespan)

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)

@app.get("/api/assistant/history")
async def assistant_history(user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    messages = await database.get_history(user["id"], limit=100)
    return {"messages": messages}

@app.delete("/api/assistant/history")
async def clear_assistant_history(user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    await database.clear_history(user["id"])
    return {"ok": True}

@app.post("/api/assistant/chat")
async def assistant_chat(data: ChatRequest, user: dict = Depends(current_user)):
    if not data.message.strip():
        raise HTTPException(status_code=400, detail="Message is empty")
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    previous = await database.get_history(user["id"], limit=20)
    conversation_history = previous + [{"role": "user", "text": data.message[:8000]}]
    conversation = "\n".join(
        f"{'Пользователь' if item['role'] == 'user' else 'NEXUS'}: {item['text']}"
        for item in conversation_history
    )
    try:
        answer = await asyncio.to_thread(
            ask_nexus,
            conversation,
            {"telegram_id": user["id"], "username": user.get("username"), "mode": "Telegram Mini App"},
        )
        await database.save_exchange(user["id"], data.message[:8000], answer)
    except Exception as exc:
        logger.exception("Mini App Gemini request or database save failed")
        raise HTTPException(
            status_code=502,
            detail=f"AI provider or database error ({type(exc).__name__}): {str(exc)[:500]}",
        ) from exc
    return {"reply": answer, "provider": "gemini"}

@app.get("/api/codex/status")
async def codex_status(user: dict = Depends(current_user)):
    import shutil
    executable = settings.codex_cli_path or "codex"
    installed = bool(shutil.which(executable) or Path(executable).is_file())
    return {
        "configured": bool(settings.xingchi_api_key and installed),
        "api_key_configured": bool(settings.xingchi_api_key),
        "cli_installed": installed,
        "model": settings.codex_model,
    }

@app.get("/api/codex/history")
async def codex_history(user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    messages = await database.get_codex_history(user["id"], limit=100)
    return {"messages": messages}

@app.delete("/api/codex/history")
async def clear_codex_history(user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    await database.clear_codex_history(user["id"])
    return {"ok": True}

@app.post("/api/codex/chat")
async def codex_chat(data: ChatRequest, user: dict = Depends(current_user)):
    if not data.message.strip():
        raise HTTPException(status_code=400, detail="Message is empty")
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    if not settings.xingchi_api_key:
        raise HTTPException(status_code=503, detail="Codex is not configured on the NEXUS server")
    previous = await database.get_codex_history(user["id"], limit=20)
    conversation_history = previous + [{"role": "user", "text": data.message[:8000]}]
    prompt = (
        "Ты Codex, отдельный AI-раздел внутри NEXUS. Отвечай на русском языке, если пользователь не попросил другой язык. "
        "Будь точным, полезным и честным. Можешь анализировать код и предлагать изменения, но работаешь в read-only sandbox: "
        "не утверждай, что изменил файлы, выполнил команды или развернул приложение. "
        "Учитывай историю этого отдельного Codex-чата.\n\n"
        + "\n".join(
            f"{'Пользователь' if item['role'] == 'user' else 'Codex'}: {item['text']}"
            for item in conversation_history
        )
        + "\nCodex:"
    )
    try:
        answer = await asyncio.to_thread(ask_codex, prompt)
        await database.save_codex_exchange(user["id"], data.message[:8000], answer)
    except Exception as exc:
        logger.exception("Codex request failed")
        raise HTTPException(
            status_code=502,
            detail=f"Codex request failed ({type(exc).__name__}): {str(exc)[:300]}",
        ) from exc
    return {"reply": answer, "model": settings.codex_model, "provider": "xingchi-codex"}

@app.get("/health")
async def health():
    return {
        "status": "online",
        "service": "NEXUS AI",
        "bot_configured": bool(settings.telegram_bot_token),
        "ai_provider": "gemini",
        "codex_configured": bool(settings.xingchi_api_key),
    }

@app.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    secret_header: str | None = Header(default=None, alias="X-Telegram-Bot-Api-Secret-Token"),
):
    if not bot:
        raise HTTPException(status_code=503, detail="Telegram bot is not configured")
    expected = hashlib.sha256(settings.telegram_bot_token.encode()).hexdigest()
    if secret_header != expected:
        raise HTTPException(status_code=403, detail="Invalid webhook secret")
    try:
        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dp.feed_update(bot, update)
    except Exception:
        logger.exception("Failed to process Telegram update")
        raise HTTPException(status_code=400, detail="Invalid update")
    return {"ok": True}


# Serve the Mini App from the same Render service, so frontend and API share one URL.
web_dir = Path(__file__).resolve().parent.parent / "web"
app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
