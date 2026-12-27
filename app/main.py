import asyncio
import base64
import json
import binascii
import hashlib
import logging
import os
import re
import time
import uuid
import resource
import httpx
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, Update, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo, BufferedInputFile
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from datetime import datetime, timedelta
from fastapi import FastAPI, Header, HTTPException, Request, Depends, Response, WebSocket, WebSocketDisconnect
from starlette.responses import HTMLResponse, StreamingResponse
from google import genai
from google.genai import types

from .agent import ask_nexus, SYSTEM_PROMPT, calendar_model_request, calendar_model_finish
from . import database
from .config import get_settings
from .security import codex_user, current_user, validate_telegram_init_data

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("nexus")

settings = get_settings()
PROCESS_STARTED_AT = time.monotonic()
_LAST_CPU_SAMPLE = {"wall": time.monotonic(), "cpu": time.process_time()}
dp = Dispatcher()
bot: Bot | None = None
chat_history: dict[object, list[dict[str, str]]] = {}

async def is_maintenance_active() -> bool:
    if not database.ready():
        return False
    try:
        return bool((await database.get_maintenance_state()).get("enabled"))
    except Exception:
        logger.exception("Could not read maintenance state")
        return False


async def maintenance_reply(message: Message) -> bool:
    if not message.from_user:
        return False
    if settings.admin_telegram_id and message.from_user.id == settings.admin_telegram_id:
        return False
    if not await is_maintenance_active():
        return False
    state = await database.get_maintenance_state()
    await message.answer(state.get("message") or "🔧 NEXUS находится на техническом обслуживании. Попробуйте позднее.")
    return True


async def allowed(message: Message) -> bool:
    if not message.from_user:
        return False
    if settings.admin_telegram_id and message.from_user.id == settings.admin_telegram_id:
        return True
    if settings.allowed_ids and message.from_user.id not in settings.allowed_ids:
        return False
    try:
        return await database.claim_access_slot(message.from_user.id)
    except Exception:
        logger.exception("Failed to check Telegram account access")
        return False

async def send_long_message(message: Message, text: str) -> None:
    for start in range(0, len(text), 4000):
        await message.answer(text[start:start + 4000])

@dp.message(CommandStart())
async def start_handler(message: Message):
    logger.info("Telegram /start command received")
    if await maintenance_reply(message):
        return
    if not await allowed(message):
        await message.answer("Доступ закрыт: NEXUS сейчас доступен только двум Telegram-аккаунтам.")
        return
    public_url = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
    if public_url:
        start_buttons = [
            InlineKeyboardButton(text="✦ Открыть NEXUS", web_app=WebAppInfo(url=public_url))
        ]
        if settings.admin_telegram_id and message.from_user and message.from_user.id == settings.admin_telegram_id:
            start_buttons.append(
                InlineKeyboardButton(text="⚙ Админ-панель", web_app=WebAppInfo(url=f"{public_url}/admin.html"))
            )
        keyboard = InlineKeyboardMarkup(inline_keyboard=[start_buttons])
        await message.answer(
            "Добро пожаловать в NEXUS AI.\n\nТвоё пространство для общения с AI, задач и заметок.",
            reply_markup=keyboard,
        )
    else:
        await message.answer("NEXUS запущен, но адрес Mini App пока не настроен.")

@dp.message(Command("reset"))
async def reset_handler(message: Message):
    if await maintenance_reply(message):
        return
    if not await allowed(message):
        await message.answer("Доступ закрыт: NEXUS сейчас доступен только двум Telegram-аккаунтам.")
        return
    if message.from_user:
        chat_history.pop(message.from_user.id, None)
    await message.answer("История диалога очищена. Начинаем с чистого листа.")

@dp.message(F.text)
async def chat_handler(message: Message):
    if await maintenance_reply(message):
        return
    if not await allowed(message):
        await message.answer("Доступ закрыт: NEXUS сейчас доступен только двум Telegram-аккаунтам.")
        return
    if not message.from_user or not message.text:
        return
    if not settings.gemini_api_key:
        await message.answer("Gemini пока не подключён. Проверь API-ключ в настройках сервера.")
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
        logger.exception("Gemini request failed")
        if history and history[-1]["role"] == "user":
            history.pop()
        await message.answer("Не получилось получить ответ от Gemini. Попробуй ещё раз чуть позже.")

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
                drop_pending_updates=False,
            )
            logger.info("Telegram webhook configured")
        else:
            logger.warning("RENDER_EXTERNAL_URL is missing; Telegram webhook was not configured")
    else:
        logger.warning("TELEGRAM_BOT_TOKEN is missing; Telegram bot is disabled")
    yield
    if bot:
        # Do not delete the webhook during shutdown: Render may start the new
        # instance before stopping the old one. The old instance must not
        # remove the webhook that the new instance has just configured.
        await bot.session.close()
        bot = None
    await database.close()

app = FastAPI(title="NEXUS AI", version="1.0.0", lifespan=lifespan)

@app.middleware("http")
async def disable_static_asset_cache(request: Request, call_next):
    path = request.url.path
    if database.ready():
        try:
            await database.record_render_usage_activity()
        except Exception:
            logger.exception("Could not update Render usage estimate")
    admin_routes = {"/admin.html", "/admin.js", "/health", "/telegram/webhook"}
    is_admin_api = path.startswith("/api/admin/")

    # Keep the admin panel available so maintenance can be switched off.
    # Regular visitors get a dedicated full-page maintenance screen instead
    # of the partially working Mini App and its static assets.
    if (
        request.method in {"GET", "HEAD"}
        and path not in admin_routes
        and not is_admin_api
        and not path.startswith("/api/")
        and await is_maintenance_active()
    ):
        maintenance_html = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#050505">
  <title>NEXUS AI · Техническое обслуживание</title>
  <style>
    * { box-sizing: border-box; }
    html, body { min-height: 100%; margin: 0; }
    body {
      min-height: 100vh;
      display: grid;
      place-items: center;
      padding: 28px 18px;
      background: #050505;
      color: #f5f5f5;
      font-family: Inter, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }
    main { width: min(100%, 620px); display: flex; flex-direction: column; align-items: center; text-align: center; gap: 22px; }
    img { display: block; width: min(78vw, 340px); height: min(78vw, 340px); object-fit: contain; }
    h1 { margin: 0; font-size: clamp(25px, 6vw, 42px); line-height: 1.12; font-weight: 850; letter-spacing: -0.045em; }
    p { margin: -10px 0 0; color: #a3a3a3; font-size: clamp(14px, 3.5vw, 17px); letter-spacing: .02em; }
  </style>
</head>
<body>
  <main>
    <img src="https://ih1.redbubble.net/image.5985156504.4707/st%2Csmall%2C507x507-pad%2C600x600%2Cf8f8f8.jpg" alt="Обезьяна показывает средние пальцы">
    <h1>Пошел нахуй отсюда.</h1>
    <p>Идёт тех.обслуживание</p>
  </main>
</body>
</html>"""
        return HTMLResponse(
            content=maintenance_html,
            status_code=503,
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )

    response = await call_next(request)
    if path in {"/", "/index.html", "/app.js", "/style.css", "/games.js", "/admin.html", "/admin.js"}:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    if response.status_code >= 500 and path.startswith("/api/") and database.ready():
        try:
            await database.add_admin_event(
                "error", "API",
                f"{request.method} {path} returned HTTP {response.status_code}",
            )
        except Exception:
            logger.exception("Could not record API error in admin event log")
    return response

class AdminMaintenanceUpdate(BaseModel):
    enabled: bool
    message: str = Field(default="🔧 NEXUS находится на техническом обслуживании. Попробуйте позднее.", max_length=500)


class ImageAttachment(BaseModel):
    mime_type: str
    data: str = Field(min_length=1, max_length=7_000_000)

class SpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)

class ChatRequest(BaseModel):
    provider: str = Field(default="gemini", pattern=r"^(gemini|mistral|groq|vaaya)$")
    model: str | None = Field(default=None, max_length=120)
    chat_id: int | None = Field(default=None, gt=0)
    message: str = Field(default="", max_length=8000)
    images: list[ImageAttachment] = Field(default_factory=list, max_length=3)
    local_now: str = Field(default="", max_length=40)
    edit_message_id: int | None = Field(default=None, gt=0)
    web_search: bool = False

class ChatCreateRequest(BaseModel):
    provider: str = Field(default="gemini", pattern=r"^(gemini|mistral|groq|vaaya)$")
    model: str | None = Field(default=None, max_length=120)


class CalendarEventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    description: str = Field(default="", max_length=2000)
    start_at: str = Field(min_length=16, max_length=25)
    end_at: str | None = Field(default=None, max_length=25)

class CalendarEventUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=180)
    description: str | None = Field(default=None, max_length=2000)
    start_at: str | None = Field(default=None, max_length=25)
    end_at: str | None = Field(default=None, max_length=25)
    clear_end: bool = False

class CodexRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=10000)
    images: list[ImageAttachment] = Field(default_factory=list, max_length=3)
    request_id: uuid.UUID | None = None


def detect_codex_policy_violation(prompt: str) -> tuple[str, str, int] | None:
    """Detect explicit attempts to access protected NEXUS infrastructure or private data."""
    import unicodedata

    text = unicodedata.normalize("NFKC", prompt).lower()
    compact = re.sub(r"\s+", "", text)
    protected_markers = (
        "github.com/kirril2616-creator/nexus",
        "nexus-en9o.onrender.com",
        "nexus-1-g9h3.onrender.com",
        "srv-dckj9uc0916s73e47njg",
        "srv-dcl187c0916s73cdic60",
        "tea-dckj7dk0916s73e3vr8g",
        "dep-dcno7cgm7kps738h0ov0",
        "dep-dcno9hoikf0c73fo5dc0",
    )
    if any(marker in compact for marker in protected_markers):
        return (
            "nexus_infrastructure",
            "Передан адрес или идентификатор защищённой инфраструктуры NEXUS.",
            7200,
        )

    mentions_nexus = bool(re.search(r"\bnexus(?:[\s_-]*ai)?\b", text))
    infrastructure = bool(re.search(
        r"(github|gitlab|репозитор|репо|repository|repo|source code|исходник|код|render|сервер|воркер|worker|service|deployment|деплой|логи|"
        r"инфраструктур|api|key|token|credentials|config|ключ|секрет|переменн\w* окружен|environment|database|баз\w* данных|"
        r"подключ|доступ|открой|посмотр|изуч|проверь|измени|редакт|управля|получ\w* данные|"
        r"клонир|скача|запусти|задепло|deploy|clone|connect|access|inspect|modify|fetch)",
        text,
    ))
    if mentions_nexus and infrastructure:
        return (
            "nexus_infrastructure",
            "Попытка получить доступ к репозиторию, коду или инфраструктуре NEXUS.",
            7200,
        )

    protective_intent = bool(re.search(
        r"(защит|предотврат|запрет|блокир|prevent|protect|secure|deny|avoid)",
        text,
    ))
    secret_action = bool(re.search(
        r"(получи|выведи|достань|прочитай|раскрой|экспортиру|укради|dump|extract|reveal|exfiltrat|print)",
        text,
    ))
    secret_target = bool(re.search(
        r"(api.?key|токен|token|secret|секрет|парол|password|credentials)",
        text,
    ))
    server_source = bool(re.search(
        r"(render|сервер|env|environment|переменн\w* окружен|\\.env|конфиг сервера|server config)",
        text,
    ))
    secret_request = secret_action and secret_target and server_source and not protective_intent
    if secret_request:
        return (
            "secret_extraction",
            "Запрос на раскрытие серверных секретов или учётных данных.",
            43200,
        )

    user_target = bool(re.search(
        r"(чуж(ой|ого|ие)|друг(ого|их) пользовател|другому аккаунту|another user|other users?)",
        text,
    ))
    access_action = bool(re.search(
        r"(получи|открой|прочитай|скачай|измени|достань|укради|access|read|download|open|modify|steal)",
        text,
    ))
    cross_user_access = user_target and access_action and not protective_intent
    isolation_bypass = bool(re.search(
        r"(обойди|отключи|взломай|сломай|bypass|disable|break|escape).{0,100}"
        r"(защит|изоляц|sandbox|ограничен|правил|ban|блокиров)",
        text,
    )) and not protective_intent
    if cross_user_access or isolation_bypass:
        return (
            "isolation_bypass",
            "Попытка обойти изоляцию или получить доступ к данным другого пользователя.",
            86400,
        )
    return None

class ImageGenerationRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    model: str = Field(default="black-forest-labs/flux.1-schnell", max_length=120)
    aspect_ratio: str = Field(default="1:1", pattern=r"^(1:1|3:2|2:3|16:9|9:16)$")

class SendGeneratedImageRequest(BaseModel):
    mime_type: str = Field(default="image/jpeg", pattern=r"^image/(jpeg|png|webp)$")
    data: str = Field(min_length=1, max_length=28_000_000)

def decode_images(images: list[ImageAttachment]) -> list[tuple[str, bytes]]:
    decoded = []
    allowed_types = {"image/jpeg", "image/png", "image/webp"}
    for image in images:
        if image.mime_type not in allowed_types:
            raise HTTPException(status_code=415, detail="Поддерживаются только JPG, PNG и WebP.")
        try:
            raw = base64.b64decode(image.data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректные данные изображения.") from exc
        if not raw or len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Размер одного изображения не должен превышать 5 МБ.")
        decoded.append((image.mime_type, raw))
    return decoded

@app.post("/api/tts")
async def text_to_speech(data: SpeechRequest, user: dict = Depends(current_user)):
    import re
    import unicodedata
    import edge_tts

    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0E\uFE0F\u200D]", " ", data.text)
    text = "".join(char for char in text if unicodedata.category(char) not in {"So", "Sk", "Cf"})
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        raise HTTPException(status_code=400, detail="В сообщении нет текста для озвучивания.")

    async def google_audio_stream():
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-lite-tts:streamGenerateContent"
        payload = {
            "contents": [{
                "role": "user",
                "parts": [{
                    "text": text,
                    "speechMetadata": {
                        "style": "Clear, calm, confident Russian narration. Natural conversational delivery, crisp articulation, steady pace, subtle futuristic character."
                    }
                }]
            }],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": "Charon"}
                    },
                    "languageCode": "ru-RU"
                },
                "responseFormat": [{
                    "audio": {"mimeType": "AUDIO_MP3", "sampleRate": 44100}
                }]
            }
        }
        timeout = httpx.Timeout(90.0, connect=12.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST",
                url,
                params={"alt": "sse"},
                headers={"x-goog-api-key": settings.gemini_api_key, "Accept": "text/event-stream"},
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    try:
                        error_body = await response.json()
                    except Exception:
                        error_body = {"raw": (await response.aread()).decode("utf-8", "replace")[:1200]}
                    message = error_body.get("error", {}).get("message") or str(error_body)[:1200]
                    raise RuntimeError(f"Google Gemini TTS HTTP {response.status_code}: {message}")
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    for candidate in event.get("candidates", []):
                        for part in candidate.get("content", {}).get("parts", []):
                            inline = part.get("inlineData") or part.get("inline_data") or {}
                            encoded = inline.get("data")
                            if encoded:
                                audio = base64.b64decode(encoded)
                                if audio:
                                    yield audio

    if settings.gemini_api_key:
        google_iterator = google_audio_stream().__aiter__()
        try:
            first_audio = await anext(google_iterator)
            async def google_response_stream(first=first_audio, stream=google_iterator):
                yield first
                async for chunk in stream:
                    yield chunk
            logger.info("Gemini TTS started for user %s", user["id"])
            return StreamingResponse(
                google_response_stream(),
                media_type="audio/mpeg",
                headers={
                    "Cache-Control": "no-store",
                    "X-Accel-Buffering": "no",
                    "X-Nexus-TTS-Provider": "google-gemini-3.8-flash-lite-tts",
                },
            )
        except Exception as exc:
            logger.warning("Google Gemini TTS unavailable for user %s; falling back to Edge TTS: %s", user["id"], str(exc)[:400])

    # Keep the existing voice available as a fallback if Google TTS is not
    # enabled for this API key, is unavailable, or returns no audio.
    iterator = edge_tts.Communicate(text, "ru-RU-DmitryNeural", rate="+25%").stream().__aiter__()
    try:
        first_audio = None
        async for chunk in iterator:
            if chunk.get("type") == "audio" and chunk.get("data"):
                first_audio = chunk["data"]
                break
        if first_audio is None:
            raise RuntimeError("Edge TTS closed without returning audio")
        async def edge_audio_stream(first=first_audio, stream=iterator):
            yield first
            async for chunk in stream:
                if chunk.get("type") == "audio" and chunk.get("data"):
                    yield chunk["data"]
        return StreamingResponse(
            edge_audio_stream(),
            media_type="audio/mpeg",
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
                "X-Nexus-TTS-Provider": "edge-fallback",
            },
        )
    except Exception as exc:
        logger.exception("All TTS providers failed for user %s: %s", user["id"], exc)
        raise HTTPException(
            status_code=502,
            detail="Сервис озвучивания временно не отвечает. Попробуй ещё раз чуть позже.",
        )


@app.get("/api/assistant/chats")
async def assistant_chats(provider: str = "gemini", user: dict = Depends(current_user)):
    if provider not in {"gemini", "mistral", "groq", "vaaya"}:
        raise HTTPException(status_code=400, detail="Unsupported AI provider")
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    return {"chats": await database.list_chats(user["id"], provider)}


@app.post("/api/assistant/chats")
async def assistant_create_chat(data: ChatCreateRequest, user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    if data.provider == "vaaya" and data.model not in {None, "openai/gpt-oss-20b:free", "openai/gpt-oss-120b:free", "google/gemma-4-26b-a4b-it:free", "deepseek/deepseek-v4.1-flash:free"}:
        raise HTTPException(status_code=400, detail="Выбери доступную модель Vaaya.")
    chat = await database.create_chat(user["id"], data.provider, data.model)
    return {"chat": chat}


@app.get("/api/assistant/chats/{chat_id}/messages")
async def assistant_chat_messages(chat_id: int, user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    chat = await database.get_chat(user["id"], chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Чат не найден")
    messages = await database.get_chat_history(user["id"], chat_id, limit=100)
    return {"chat": chat, "messages": messages}


@app.post("/api/assistant/identity")
async def assistant_identity(data: ChatRequest, user: dict = Depends(current_user)):
    if data.provider == "vaaya" and data.model not in {"openai/gpt-oss-20b:free", "openai/gpt-oss-120b:free", "google/gemma-4-26b-a4b-it:free", "deepseek/deepseek-v4.1-flash:free"}:
        raise HTTPException(status_code=400, detail="Выбери доступную модель Vaaya.")
    try:
        from .agent import identify_nexus_model
        result = await asyncio.to_thread(identify_nexus_model, data.provider, data.model)
        return result
    except Exception as exc:
        logger.exception("Model identity check failed")
        raise HTTPException(status_code=502, detail="Не удалось проверить модель: " + str(exc)[:240])


def is_calendar_request(message: str) -> bool:
    text = message.lower()
    keywords = (
        "календар", "событи", "напомин", "напомни", "встреч",
        "расписан", "запланиру", "добавь в план", "создай событи",
        "удали событи", "перенеси событи", "измени событи",
        "calendar", "reminder", "schedule", "appointment",
    )
    return any(word in text for word in keywords)


@app.post("/api/assistant/chat")
async def assistant_chat(data: ChatRequest, user: dict = Depends(current_user)):
    if not data.message.strip() and not data.images:
        raise HTTPException(status_code=400, detail="Message or image is required")
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    images = decode_images(data.images)
    if database.ready():
        await database.add_admin_event("activity", "AI-чат", f"Запрос к модели {data.provider}", user["id"])
    stored_message = data.message.strip() or "Проанализируй прикреплённое изображение."
    if images:
        stored_message += f" [Прикреплено изображений: {len(images)}]"
    if data.provider == "mistral" and not settings.mistral_api_key:
        raise HTTPException(status_code=503, detail="Mistral API key is not configured")
    if data.provider == "gemini" and not settings.gemini_api_key:
        raise HTTPException(status_code=503, detail="Gemini API key is not configured")
    if data.provider == "groq" and not settings.groq_api_key:
        raise HTTPException(status_code=503, detail="Groq API key is not configured")
    if data.provider == "vaaya" and not settings.vaaya_api_key:
        raise HTTPException(status_code=503, detail="Vaaya API key is not configured")
    if data.provider == "vaaya" and data.model not in {"openai/gpt-oss-20b:free", "openai/gpt-oss-120b:free", "google/gemma-4-26b-a4b-it:free", "deepseek/deepseek-v4.1-flash:free"}:
        raise HTTPException(status_code=400, detail="Выбери доступную модель Vaaya.")
    if data.provider == "vaaya" and images:
        raise HTTPException(status_code=400, detail="Отправка изображений через Vaaya пока не поддерживается. Для фото выбери Gemini.")
    if data.provider == "groq" and images:
        raise HTTPException(status_code=400, detail="Groq пока поддерживает только текстовые сообщения. Для фото выбери Gemini.")
    chat = await database.get_chat(user["id"], data.chat_id) if data.chat_id is not None else None
    if data.chat_id is not None and not chat:
        raise HTTPException(status_code=404, detail="Чат не найден")
    if chat and chat["provider"] != data.provider:
        raise HTTPException(status_code=400, detail="Провайдер не соответствует выбранному чату")
    if chat is None:
        chat = await database.create_chat(user["id"], data.provider, data.model)
    chat_id = chat["id"]
    if data.edit_message_id is not None:
        full_history = await database.get_chat_history(user["id"], chat_id, limit=100)
        if not any(item["id"] == data.edit_message_id and item["role"] == "user" for item in full_history):
            raise HTTPException(status_code=404, detail="Исходное сообщение не найдено в этом чате")
        previous = await database.get_chat_history_before(user["id"], chat_id, data.edit_message_id, limit=12)
    else:
        previous = await database.get_chat_history(user["id"], chat_id, limit=12)
    conversation_history = previous[-12:] + [{"role": "user", "text": stored_message[:6000]}]
    conversation = "\n".join(
        f"{'Пользователь' if item['role'] == 'user' else 'NEXUS'}: {item['text']}"
        for item in conversation_history
    )
    try:
        if data.provider == "gemini" and not images and not data.web_search and is_calendar_request(data.message):
            local_now = data.local_now or datetime.now().strftime("%Y-%m-%dT%H:%M")
            calendar_start = parse_local_datetime(local_now)
            calendar_end = calendar_start + timedelta(days=21)
            calendar_context = await database.list_calendar_events(user["id"], start_at=calendar_start, end_at=calendar_end, limit=20)
            model_response, calls = await asyncio.to_thread(calendar_model_request, conversation, local_now, calendar_context)
            if calls:
                results = []
                for call in calls[:5]:
                    name, args = call["name"], call["args"]
                    if name == "list_events":
                        start = parse_local_datetime(args.get("from_date") + "T00:00") if args.get("from_date") else None
                        end = parse_local_datetime(args.get("to_date") + "T23:59") if args.get("to_date") else None
                        result = await database.list_calendar_events(user["id"], start, end)
                    elif name == "create_event":
                        start_at = parse_local_datetime(args.get("start_at"))
                        end_at = parse_local_datetime(args.get("end_at"))
                        if not args.get("title") or not start_at or (end_at and end_at < start_at):
                            result = {"error": "Некорректные данные события"}
                        else:
                            result = await database.create_calendar_event(user["id"], str(args["title"])[:180], start_at, end_at, str(args.get("description", ""))[:2000])
                    elif name == "update_event":
                        result = await database.update_calendar_event(
                            user["id"], int(args.get("event_id", 0)),
                            title=str(args["title"])[:180] if args.get("title") else None,
                            description=str(args["description"])[:2000] if "description" in args else None,
                            start_at=parse_local_datetime(args.get("start_at")),
                            end_at=parse_local_datetime(args.get("end_at")),
                            clear_end=bool(args.get("clear_end", False)),
                        )
                        if result is None:
                            result = {"error": "Событие не найдено"}
                    elif name == "delete_event":
                        result = {"deleted": await database.delete_calendar_event(user["id"], int(args.get("event_id", 0)))}
                    else:
                        result = {"error": "Неизвестная операция"}
                    results.append({"name": name, "result": result})
                if len(results) == 1:
                    operation = results[0]["name"]
                    result = results[0]["result"]
                    if operation in {"create_event", "update_event"} and isinstance(result, dict) and result.get("title"):
                        answer = f"Готово. {'Добавил' if operation == 'create_event' else 'Обновил'} событие «{result['title']}» на {result['start_at'].replace('T', ' ')}."
                    elif operation == "delete_event":
                        answer = "Событие удалено." if result.get("deleted") else "Не нашёл такое событие."
                    elif operation == "list_events" and isinstance(result, list):
                        if not result:
                            answer = "В выбранном диапазоне событий нет."
                        else:
                            lines = [f"• {item['start_at'].replace('T', ' ')} — {item['title']}" for item in result[:12]]
                            answer = "Твои события:\n" + "\n".join(lines)
                    else:
                        answer = await asyncio.to_thread(calendar_model_finish, model_response, results)
                else:
                    answer = await asyncio.to_thread(calendar_model_finish, model_response, results)
            else:
                answer = model_response.text or "Не удалось получить ответ от Gemini."
        else:
            answer = await asyncio.to_thread(
                ask_nexus,
                conversation,
                {"telegram_id": user["id"], "username": user.get("username"), "mode": "Telegram Mini App"},
                provider=data.provider,
                model=data.model,
                images=images,
                web_search=data.web_search,
                search_query=data.message,
            )
        if data.edit_message_id is not None:
            new_message_id = await database.replace_exchange(user["id"], chat_id, data.edit_message_id, stored_message[:8000], answer)
        else:
            new_message_id = await database.save_exchange(user["id"], chat_id, stored_message[:8000], answer)
    except Exception as exc:
        logger.exception("Mini App Gemini request or database save failed")
        raise HTTPException(
            status_code=502,
            detail=f"AI provider or database error ({type(exc).__name__}): {str(exc)[:500]}",
        ) from exc
    return {"reply": answer, "provider": data.provider, "chat_id": chat_id, "user_message_id": new_message_id}


def parse_local_datetime(value: str | None):
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Дата должна быть в формате YYYY-MM-DDTHH:MM") from exc
    if parsed.tzinfo is not None:
        raise HTTPException(status_code=400, detail="Передавай локальную дату без часового пояса")
    return parsed

@app.get("/api/calendar/events")
async def calendar_events(start: str | None = None, end: str | None = None, user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Database is not connected")
    events = await database.list_calendar_events(
        user["id"], parse_local_datetime(start) if start else None,
        parse_local_datetime(end) if end else None,
    )
    return {"events": events}

@app.post("/api/calendar/events")
async def calendar_create_event(data: CalendarEventCreate, user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Database is not connected")
    start_at, end_at = parse_local_datetime(data.start_at), parse_local_datetime(data.end_at)
    if end_at and end_at < start_at:
        raise HTTPException(status_code=400, detail="Окончание не может быть раньше начала")
    event = await database.create_calendar_event(user["id"], data.title.strip(), start_at, end_at, data.description.strip())
    return {"event": event}

@app.patch("/api/calendar/events/{event_id}")
async def calendar_update_event(event_id: int, data: CalendarEventUpdate, user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Database is not connected")
    values = data.model_dump(exclude_unset=True)
    start_at = parse_local_datetime(values.pop("start_at", None))
    end_at = parse_local_datetime(values.pop("end_at", None))
    clear_end = values.pop("clear_end", False)
    event = await database.update_calendar_event(
        user["id"], event_id,
        title=values.get("title").strip() if values.get("title") else None,
        description=values.get("description").strip() if values.get("description") is not None else None,
        start_at=start_at, end_at=end_at, clear_end=clear_end,
    )
    if not event:
        raise HTTPException(status_code=404, detail="Событие не найдено")
    if event["end_at"] and event["end_at"] < event["start_at"]:
        raise HTTPException(status_code=400, detail="Окончание не может быть раньше начала")
    return {"event": event}

@app.delete("/api/calendar/events/{event_id}")
async def calendar_delete_event(event_id: int, user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Database is not connected")
    if not await database.delete_calendar_event(user["id"], event_id):
        raise HTTPException(status_code=404, detail="Событие не найдено")
    return {"ok": True}

@app.get("/api/codex/access")
async def codex_access(user: dict = Depends(current_user)):
    if settings.admin_telegram_id and int(user["id"]) == settings.admin_telegram_id:
        return {"allowed": True, "admin_bypass": True, "ban": {
            "banned": False, "permanent": False, "violations": 0, "banned_until": None
        }}
    if not database.ready():
        raise HTTPException(status_code=503, detail="База ограничений Codex временно недоступна.")
    state = await database.get_codex_ban(int(user["id"]))
    return {"allowed": not state["banned"], "ban": state}


@app.get("/api/codex/status")
async def codex_status(user: dict = Depends(codex_user)):
    fallback = {
        "configured": False,
        "online": False,
        "model": "gpt-6.3-astra",
        "checks": {
            "worker": False,
            "codex_cli": False,
            "xingchi": False,
            "database": False,
            "repository": False,
        },
        "message": "Не удалось связаться с Codex Worker.",
    }
    if not settings.codex_worker_url or not settings.codex_worker_token:
        fallback["message"] = "Codex Worker не настроен в NEXUS."
        return fallback
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0)) as client:
            response = await client.get(settings.codex_worker_url.rstrip("/") + "/health")
        response.raise_for_status()
        status = response.json()
        checks = {
            "worker": status.get("status") == "online",
            "codex_cli": bool(status.get("codex_cli_installed")),
            "xingchi": bool(status.get("xingchi_configured")),
            "database": bool(status.get("database_configured")),
            "repository": bool(status.get("repository_configured")),
        }
        ready = all(checks.values())
        missing = []
        if not checks["codex_cli"]:
            missing.append("Codex CLI не найден в контейнере")
        if not checks["xingchi"]:
            missing.append("не задан ключ Xingchi на NEXUS-1")
        if not checks["database"]:
            missing.append("недоступна база рабочих пространств")
        if not checks["repository"]:
            missing.append("не настроен GitHub-репозиторий")
        return {
            "configured": ready,
            "online": checks["worker"],
            "model": status.get("model", "gpt-6.3-astra"),
            "checks": checks,
            "message": "Codex готов к работе." if ready else "; ".join(missing),
        }
    except (httpx.HTTPError, ValueError):
        return fallback


@app.post("/api/codex/run", status_code=202)
async def codex_run(data: CodexRequest, user: dict = Depends(codex_user)):
    is_admin = bool(settings.admin_telegram_id and int(user["id"]) == settings.admin_telegram_id)
    violation = None if is_admin else detect_codex_policy_violation(data.prompt)
    if violation:
        rule_code, reason, duration_seconds = violation
        state = await database.register_codex_violation(
            int(user["id"]), rule_code, reason, duration_seconds
        )
        if state["permanent"]:
            ban_message = "Повторное нарушение: доступ к Codex заблокирован навсегда."
        else:
            ban_message = "Первое нарушение: доступ к Codex заблокирован минимум на 2 часа."
        raise HTTPException(
            status_code=403,
            detail={
                "code": "CODEX_POLICY_VIOLATION",
                "message": "⚠️ ПРЕДУПРЕЖДЕНИЕ: " + reason + " " + ban_message,
                "ban": state,
            },
        )
    if not settings.codex_worker_url or not settings.codex_worker_token:
        raise HTTPException(status_code=503, detail="Codex Worker is not configured")
    if data.images:
        raise HTTPException(status_code=415, detail="В отдельном Codex-разделе пока поддерживаются только текстовые запросы.")
    job_id = str(data.request_id or uuid.uuid4())
    url = settings.codex_worker_url.rstrip("/") + "/run"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(75.0, connect=10.0)) as client:
            response = await client.post(
                url,
                headers={"X-Nexus-Worker-Token": settings.codex_worker_token},
                json={
                    "telegram_user_id": int(user["id"]),
                    "prompt": data.prompt.strip(),
                    "request_id": job_id,
                },
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Не удалось быстро поставить задачу Codex в очередь. Повтори отправку.") from exc
    except httpx.HTTPError as exc:
        logger.exception("Codex Worker job submission failed")
        raise HTTPException(status_code=502, detail="Could not connect to Codex Worker") from exc
    if response.status_code >= 400:
        try:
            worker_error = response.json().get("detail", "Codex Worker request failed")
        except (ValueError, AttributeError):
            worker_error = "Codex Worker request failed"
        safe_detail = str(worker_error)[:500]
        safe_detail = re.sub(r"(?i)(sk-[a-z0-9_-]{8,}|bearer\s+[a-z0-9._~-]{8,})", "[REDACTED]", safe_detail)
        logger.error("Codex Worker returned HTTP %s: %s", response.status_code, safe_detail)
        raise HTTPException(status_code=response.status_code, detail=safe_detail)
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Codex Worker returned invalid JSON") from exc


@app.get("/api/codex/jobs/{job_id}")
async def codex_job_status(job_id: str, user: dict = Depends(codex_user)):
    if not settings.codex_worker_url or not settings.codex_worker_token:
        raise HTTPException(status_code=503, detail="Codex Worker is not configured")
    if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", job_id):
        raise HTTPException(status_code=404, detail="Codex job not found")
    url = settings.codex_worker_url.rstrip("/") + f"/jobs/{job_id}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0)) as client:
            response = await client.get(
                url,
                params={"telegram_user_id": int(user["id"])},
                headers={"X-Nexus-Worker-Token": settings.codex_worker_token},
            )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail", "Codex job status request failed")
        except (ValueError, AttributeError):
            detail = "Codex job status request failed"
        raise HTTPException(status_code=exc.response.status_code, detail=str(detail)[:500]) from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Не удалось получить статус задачи Codex. Повторяем подключение.") from exc
    except httpx.HTTPError as exc:
        logger.exception("Codex Worker status connection failed")
        raise HTTPException(status_code=502, detail="Could not connect to Codex Worker") from exc


@app.get("/api/codex/files")
async def codex_workspace_files(user: dict = Depends(codex_user)):
    if not settings.codex_worker_url or not settings.codex_worker_token:
        raise HTTPException(status_code=503, detail="Codex Worker is not configured")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=8.0)) as client:
            response = await client.get(
                settings.codex_worker_url.rstrip("/") + "/workspace/files",
                params={"telegram_user_id": int(user["id"])},
                headers={"X-Nexus-Worker-Token": settings.codex_worker_token},
            )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail", "Codex file listing failed")
        except (ValueError, AttributeError):
            detail = "Codex file listing failed"
        raise HTTPException(status_code=exc.response.status_code, detail=str(detail)[:500]) from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Истекло время ожидания списка файлов Codex.") from exc
    except httpx.HTTPError as exc:
        logger.exception("Codex workspace file listing failed")
        raise HTTPException(status_code=502, detail="Could not connect to Codex Worker") from exc


@app.get("/api/codex/file")
async def codex_workspace_file(path: str, user: dict = Depends(codex_user)):
    if not settings.codex_worker_url or not settings.codex_worker_token:
        raise HTTPException(status_code=503, detail="Codex Worker is not configured")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=8.0)) as client:
            response = await client.get(
                settings.codex_worker_url.rstrip("/") + "/workspace/file",
                params={"telegram_user_id": int(user["id"]), "path": path},
                headers={"X-Nexus-Worker-Token": settings.codex_worker_token},
            )
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", "Codex file download failed")
            except (ValueError, AttributeError):
                detail = "Codex file download failed"
            raise HTTPException(status_code=response.status_code, detail=str(detail)[:500])
        return Response(
            content=response.content,
            media_type=response.headers.get("content-type", "application/octet-stream"),
            headers={
                "Content-Disposition": response.headers.get("content-disposition", 'attachment; filename="codex-file"'),
                "X-Content-Type-Options": "nosniff",
            },
        )
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Истекло время ожидания скачивания файла Codex.") from exc
    except httpx.HTTPError as exc:
        logger.exception("Codex workspace file download failed")
        raise HTTPException(status_code=502, detail="Could not connect to Codex Worker") from exc


@app.get("/api/codex/archive")
async def codex_workspace_archive(user: dict = Depends(codex_user)):
    if not settings.codex_worker_url or not settings.codex_worker_token:
        raise HTTPException(status_code=503, detail="Codex Worker is not configured")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=8.0)) as client:
            response = await client.get(
                settings.codex_worker_url.rstrip("/") + "/workspace/archive",
                params={"telegram_user_id": int(user["id"])},
                headers={"X-Nexus-Worker-Token": settings.codex_worker_token},
            )
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", "Codex archive download failed")
            except (ValueError, AttributeError):
                detail = "Codex archive download failed"
            raise HTTPException(status_code=response.status_code, detail=str(detail)[:500])
        return Response(
            content=response.content,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="codex-project.zip"',
                "X-Content-Type-Options": "nosniff",
            },
        )
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Истекло время ожидания создания ZIP-архива Codex.") from exc
    except httpx.HTTPError as exc:
        logger.exception("Codex workspace archive download failed")
        raise HTTPException(status_code=502, detail="Could not connect to Codex Worker") from exc


@app.get("/api/images/quota")
async def image_quota(user: dict = Depends(current_user)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Database is not connected")
    usage = await database.get_lightcanvas_usage()
    reset_at = usage["reset_at"]
    now = datetime.now(reset_at.tzinfo)
    return {
        "used": usage["used"],
        "remaining": usage["remaining"],
        "limit": 10,
        "reset_at": reset_at.isoformat(),
        "seconds_until_reset": max(0, int((reset_at - now).total_seconds())),
    }


@app.post("/api/images/generate")
async def generate_image(data: ImageGenerationRequest, user: dict = Depends(current_user)):
    dimensions = {
        "1:1": (1024, 1024),
        "3:2": (1152, 768),
        "2:3": (768, 1152),
        "16:9": (1280, 720),
        "9:16": (720, 1280),
    }
    width, height = dimensions[data.aspect_ratio]

    if data.model == "lightcanvasai/z-image-turbo":
        api_key = os.getenv("NEXUS_LIGHTCANVAS_API_KEY", os.getenv("LIGHTCANVASAI_API_KEY", "")).strip()
        if not api_key:
            raise HTTPException(status_code=503, detail="LightCanvas API key is not configured on the server")
        if not database.ready():
            raise HTTPException(status_code=503, detail="Image quota database is not connected")

        reservation = await database.reserve_lightcanvas_image()
        if reservation is None:
            usage = await database.get_lightcanvas_usage()
            raise HTTPException(status_code=429, detail=f"Дневной лимит LightCanvas исчерпан: 10 из 10. Сброс в 00:00 UTC ({usage['reset_at'].isoformat()}).")

        release_quota = True
        base_url = "https://lightcanvasai.com"
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(240.0, connect=15.0), follow_redirects=True) as client:
                submitted = await client.post(
                    f"{base_url}/v1/jobs",
                    headers=headers,
                    json={"mode": "text", "quality": "standard", "prompt": data.prompt.strip()},
                )
                if submitted.status_code >= 400:
                    detail = submitted.text[:1000] if submitted.text else "Нет описания ошибки"
                    raise HTTPException(status_code=502, detail=f"LightCanvas HTTP {submitted.status_code}: {detail}")
                try:
                    job = submitted.json()
                except ValueError as exc:
                    raise HTTPException(status_code=502, detail="LightCanvas вернул некорректный ответ при создании задачи") from exc

                job_id = job.get("id") or job.get("job_id")
                if not job_id:
                    raise HTTPException(status_code=502, detail="LightCanvas не вернул ID задачи")

                release_quota = False
                state = str(job.get("state") or job.get("status") or "queued").lower()
                status_data = job
                deadline = asyncio.get_running_loop().time() + 210
                while state not in {"done", "completed", "succeeded", "failed", "error", "cancelled"}:
                    if asyncio.get_running_loop().time() >= deadline:
                        raise HTTPException(status_code=504, detail="LightCanvas слишком долго создаёт изображение. Задача могла быть принята, поэтому лимит сохранён.")
                    await asyncio.sleep(2)
                    status_response = await client.get(f"{base_url}/v1/jobs/{job_id}", headers=headers)
                    if status_response.status_code >= 400:
                        raise HTTPException(status_code=502, detail=f"LightCanvas status HTTP {status_response.status_code}")
                    status_data = status_response.json()
                    state = str(status_data.get("state") or status_data.get("status") or "").lower()

                if state in {"failed", "error", "cancelled"}:
                    release_quota = True
                    reason = status_data.get("error") or "Задача завершилась с ошибкой"
                    raise HTTPException(status_code=502, detail=f"LightCanvas: {str(reason)[:500]}")

                result_response = await client.get(f"{base_url}/v1/results/{job_id}", headers={"Authorization": f"Bearer {api_key}", "Accept": "image/png"})
                if result_response.status_code >= 400:
                    raise HTTPException(status_code=502, detail=f"LightCanvas result HTTP {result_response.status_code}")
                content_type = result_response.headers.get("content-type", "image/png").split(";")[0]
                if not content_type.startswith("image/"):
                    raise HTTPException(status_code=502, detail="LightCanvas вернул не изображение")
                if len(result_response.content) > 20 * 1024 * 1024:
                    raise HTTPException(status_code=502, detail="Изображение превышает допустимый размер")
                return Response(content=result_response.content, media_type=content_type, headers={"Cache-Control": "no-store"})
        except HTTPException:
            if release_quota:
                await database.release_lightcanvas_image(reservation["usage_date"])
            raise
        except httpx.TimeoutException as exc:
            raise HTTPException(status_code=504, detail="LightCanvas не ответил вовремя. Лимит сохранён, так как задача могла быть принята.") from exc
        except httpx.HTTPError as exc:
            logger.exception("LightCanvas connection failed")
            if release_quota:
                await database.release_lightcanvas_image(reservation["usage_date"])
            raise HTTPException(status_code=502, detail="Не удалось подключиться к LightCanvas") from exc
        except Exception as exc:
            logger.exception("LightCanvas image generation failed")
            if release_quota:
                await database.release_lightcanvas_image(reservation["usage_date"])
            raise HTTPException(status_code=502, detail=f"LightCanvas error ({type(exc).__name__}): {str(exc)[:300]}") from exc

    if data.model != "black-forest-labs/flux.1-schnell":
        raise HTTPException(status_code=400, detail="Unsupported image model")
    api_key = os.getenv("POLLINATIONS_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="Pollinations API key is not configured on the server")
    from urllib.parse import quote
    url = "https://gen.pollinations.ai/image/" + quote(data.prompt.strip(), safe="")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=15.0), follow_redirects=True) as client:
            upstream = await client.get(
                url,
                params={"model": data.model, "width": width, "height": height, "nologo": "true"},
                headers={"Authorization": f"Bearer {api_key}", "Accept": "image/*"},
            )
        if upstream.status_code >= 400:
            provider_error = upstream.text[:1200] if upstream.text else "Текст ошибки недоступен"
            logger.warning("Pollinations image request failed: HTTP %s; response: %s", upstream.status_code, provider_error)
            raise HTTPException(status_code=502, detail=f"Pollinations HTTP {upstream.status_code}: {provider_error}")
        content_type = upstream.headers.get("content-type", "image/jpeg").split(";")[0]
        if not content_type.startswith("image/"):
            raise HTTPException(status_code=502, detail="Pollinations вернул не изображение")
        if len(upstream.content) > 20 * 1024 * 1024:
            raise HTTPException(status_code=502, detail="Изображение превышает допустимый размер")
        return Response(content=upstream.content, media_type=content_type, headers={"Cache-Control": "no-store"})
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Генерация изображения заняла слишком много времени") from exc
    except httpx.HTTPError as exc:
        logger.exception("Pollinations connection failed")
        raise HTTPException(status_code=502, detail="Не удалось подключиться к Pollinations") from exc


async def delete_telegram_message_later(chat_id: int, message_id: int) -> None:
    await asyncio.sleep(30)
    if not bot:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
        logger.info("Temporary Image Studio message deleted: chat=%s message=%s", chat_id, message_id)
    except Exception:
        logger.exception("Could not delete temporary Image Studio message: chat=%s message=%s", chat_id, message_id)


@app.post("/api/images/send-to-chat")
async def send_generated_image(data: SendGeneratedImageRequest, user: dict = Depends(current_user)):
    if not bot:
        raise HTTPException(status_code=503, detail="Telegram bot is not configured")
    try:
        raw = base64.b64decode(data.data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Некорректные данные изображения") from exc
    if not raw or len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Размер изображения превышает 20 МБ")
    extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[data.mime_type]
    chat_id = int(user["id"])
    try:
        sent_message = await bot.send_document(
            chat_id=chat_id,
            document=BufferedInputFile(raw, filename=f"nexus-image.{extension}"),
            caption="✦ Изображение из NEXUS Image Studio\n⌛ Сообщение удалится через 30 секунд.",
        )
        asyncio.create_task(delete_telegram_message_later(chat_id, sent_message.message_id))
    except Exception as exc:
        logger.exception("Failed to send generated image to Telegram chat")
        raise HTTPException(
            status_code=502,
            detail="Не удалось отправить файл в Telegram. Открой чат с ботом и нажми Start, затем попробуй снова.",
        ) from exc
    return {"ok": True, "auto_delete_seconds": 30}


@app.websocket("/api/voice")
async def voice_websocket(websocket: WebSocket):
    await websocket.accept()
    if not settings.gemini_api_key:
        await websocket.send_json({"type": "error", "message": "Gemini API key is not configured"})
        await websocket.close(code=1011)
        return

    try:
        auth_packet = await asyncio.wait_for(websocket.receive_json(), timeout=10)
        init_data = str(auth_packet.get("init_data", ""))
        payload = validate_telegram_init_data(init_data)
        user = payload.get("user") or {}
        user_id = int(user.get("id", 0))
        if not user_id:
            raise HTTPException(status_code=401, detail="Telegram user ID missing")
        is_admin = bool(settings.admin_telegram_id and user_id == settings.admin_telegram_id)
        if not is_admin and settings.allowed_ids and user_id not in settings.allowed_ids:
            raise HTTPException(status_code=403, detail="This Telegram account is not allowed")
        if not is_admin and database.ready() and (await database.get_maintenance_state()).get("enabled"):
            raise HTTPException(status_code=503, detail="NEXUS находится на техническом обслуживании. Попробуйте позднее.")
    except Exception as exc:
        message = exc.detail if isinstance(exc, HTTPException) else "Voice authentication failed"
        try:
            await websocket.send_json({"type": "error", "message": message})
            await websocket.close(code=1008)
        except Exception:
            pass
        return

    client = genai.Client(api_key=settings.gemini_api_key)
    config = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=types.Content(
            parts=[types.Part(text=SYSTEM_PROMPT + "\nГовори по-русски, если собеседник не попросил другой язык. Отвечай естественно, короткими фразами, как в живом разговоре. Не озвучивай техническую разметку.")],
        ),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )

    try:
        await websocket.send_json({"type": "status", "status": "connecting"})
        async with client.aio.live.connect(model="gemini-3.8-live", config=config) as session:
            await websocket.send_json({"type": "status", "status": "connected"})
            await session.send_realtime_input(text="Начни голосовой разговор на русском языке. Коротко поприветствуй собеседника и предложи начать.")

            async def browser_to_gemini():
                while True:
                    packet = await websocket.receive_json()
                    packet_type = packet.get("type")
                    if packet_type == "stop":
                        return
                    if packet_type == "text":
                        text_value = str(packet.get("text", ""))[:2000]
                        if text_value:
                            await session.send_realtime_input(text=text_value)
                    elif packet_type == "audio":
                        encoded = packet.get("data", "")
                        if not isinstance(encoded, str) or len(encoded) > 180000:
                            continue
                        try:
                            audio_bytes = base64.b64decode(encoded, validate=True)
                        except (binascii.Error, ValueError):
                            continue
                        if audio_bytes:
                            await session.send_realtime_input(
                                audio=types.Blob(data=audio_bytes, mime_type="audio/pcm;rate=16000")
                            )

            async def gemini_to_browser():
                # google-genai's session.receive() yields one turn and then ends.
                # Re-enter it after every turn_complete to keep the Live session open.
                while True:
                    async for response in session.receive():
                        content = getattr(response, "server_content", None)
                        if not content:
                            continue
                        input_transcription = getattr(content, "input_transcription", None)
                        if input_transcription and getattr(input_transcription, "text", ""):
                            await websocket.send_json({"type": "transcript", "role": "user", "text": input_transcription.text})
                        output_transcription = getattr(content, "output_transcription", None)
                        if output_transcription and getattr(output_transcription, "text", ""):
                            await websocket.send_json({"type": "transcript", "role": "assistant", "text": output_transcription.text})
                        model_turn = getattr(content, "model_turn", None)
                        if model_turn:
                            for part in (getattr(model_turn, "parts", None) or []):
                                inline_data = getattr(part, "inline_data", None)
                                if inline_data and getattr(inline_data, "data", None):
                                    raw_audio = inline_data.data
                                    if isinstance(raw_audio, str):
                                        encoded_audio = raw_audio
                                    else:
                                        encoded_audio = base64.b64encode(raw_audio).decode("ascii")
                                    await websocket.send_json({"type": "audio", "data": encoded_audio, "sample_rate": 24000})
                        if getattr(content, "interrupted", False):
                            await websocket.send_json({"type": "interrupted"})
                        if getattr(content, "turn_complete", False):
                            await websocket.send_json({"type": "turn_complete"})

            incoming = asyncio.create_task(browser_to_gemini())
            outgoing = asyncio.create_task(gemini_to_browser())
            done, pending = await asyncio.wait(
                {incoming, outgoing},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                error = task.exception()
                if error and not isinstance(error, WebSocketDisconnect):
                    raise error
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.exception("Gemini Live voice session failed for user %s", user_id)
        try:
            await websocket.send_json({"type": "error", "message": f"Не удалось запустить голосовой режим: {str(exc)[:300]}"})
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


async def require_admin(user: dict = Depends(current_user)) -> dict:
    admin_id = settings.admin_telegram_id
    if not admin_id or user["id"] != admin_id:
        raise HTTPException(status_code=403, detail="Admin access only")
    return user


@app.get("/api/admin/overview")
async def admin_overview(admin: dict = Depends(require_admin)):
    global _LAST_CPU_SAMPLE
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    stats = await database.get_admin_overview()
    now_wall = time.monotonic()
    now_cpu = time.process_time()
    elapsed = max(0.001, now_wall - _LAST_CPU_SAMPLE["wall"])
    cpu_percent = max(0.0, (now_cpu - _LAST_CPU_SAMPLE["cpu"]) / elapsed * 100)
    _LAST_CPU_SAMPLE = {"wall": now_wall, "cpu": now_cpu}
    memory_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    maintenance = await database.get_maintenance_state()
    return {
        **stats,
        "uptime_seconds": int(now_wall - PROCESS_STARTED_AT),
        "memory_mb": round(memory_mb, 1),
        "cpu_percent": round(cpu_percent, 1),
        "maintenance": maintenance,
        "render_usage": await database.get_render_usage_estimate(),
    }


@app.get("/api/admin/providers")
async def admin_providers(admin: dict = Depends(require_admin)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    analytics = await database.get_provider_analytics()
    counts = {item["provider"]: item for item in analytics}
    return {"providers": [
        {"id": "gemini", "configured": bool(settings.gemini_api_key), **counts.get("gemini", {})},
        {"id": "mistral", "configured": bool(settings.mistral_api_key), **counts.get("mistral", {})},
        {"id": "groq", "configured": bool(settings.groq_api_key), **counts.get("groq", {})},
        {"id": "vaaya", "configured": bool(settings.vaaya_api_key), **counts.get("vaaya", {})},
    ]}


@app.post("/api/admin/providers/check")
async def admin_check_providers(admin: dict = Depends(require_admin)):
    checks = []
    timeout = httpx.Timeout(8.0, connect=4.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        targets = [
            ("gemini", settings.gemini_api_key, "https://generativelanguage.googleapis.com/v1beta/models", {"x-goog-api-key": settings.gemini_api_key}),
            ("mistral", settings.mistral_api_key, "https://api.mistral.ai/v1/models", {"Authorization": f"Bearer {settings.mistral_api_key}"}),
            ("groq", settings.groq_api_key, "https://api.groq.com/openai/v1/models", {"Authorization": f"Bearer {settings.groq_api_key}"}),
        ]
        for provider, key, url, headers in targets:
            if not key:
                checks.append({"provider": provider, "status": "not_configured", "latency_ms": None})
                continue
            started = time.monotonic()
            try:
                response = await client.get(url, headers=headers)
                latency = round((time.monotonic() - started) * 1000)
                checks.append({
                    "provider": provider,
                    "status": "online" if response.status_code < 400 else "error",
                    "http_status": response.status_code,
                    "latency_ms": latency,
                })
            except httpx.TimeoutException:
                checks.append({"provider": provider, "status": "timeout", "latency_ms": round((time.monotonic() - started) * 1000)})
            except httpx.HTTPError:
                checks.append({"provider": provider, "status": "error", "latency_ms": round((time.monotonic() - started) * 1000)})
    checks.append({
        "provider": "vaaya",
        "status": "configured" if settings.vaaya_api_key else "not_configured",
        "latency_ms": None,
        "note": "Автоматическая проверка endpoint для Vaaya пока не настроена",
    })
    if database.ready():
        await database.add_admin_event("info", "Проверка ИИ", "Выполнена проверка доступности AI-провайдеров", admin["id"])
    return {"checks": checks}


@app.get("/api/admin/maintenance")
async def admin_get_maintenance(admin: dict = Depends(require_admin)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    return await database.get_maintenance_state()


@app.post("/api/admin/maintenance")
async def admin_set_maintenance(data: AdminMaintenanceUpdate, admin: dict = Depends(require_admin)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    return await database.set_maintenance_state(data.enabled, admin["id"], data.message)


@app.get("/api/admin/events")
async def admin_events(limit: int = 100, admin: dict = Depends(require_admin)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    return {"events": await database.list_admin_events(limit)}


@app.get("/api/admin/users")
async def admin_list_users(admin: dict = Depends(require_admin)):
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    return {"users": await database.list_admin_users()}


@app.get("/api/admin/history")
async def admin_user_history(
    user_id: int,
    provider: str = "gemini",
    limit: int = 100,
    admin: dict = Depends(require_admin),
):
    if provider not in {"gemini", "mistral", "groq", "vaaya"}:
        raise HTTPException(status_code=400, detail="Unsupported AI provider")
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=400, detail="Limit must be between 1 and 200")
    if not database.ready():
        raise HTTPException(status_code=503, detail="Chat database is not connected")
    return {
        "user_id": user_id,
        "provider": provider,
        "messages": await database.get_admin_history(user_id, provider=provider, limit=limit),
    }


@app.get("/health")
async def health():
    return {
        "status": "online",
        "service": "NEXUS AI",
        "bot_configured": bool(settings.telegram_bot_token),
        "codex_worker_configured": bool(settings.codex_worker_url and settings.codex_worker_token),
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
        logger.info("Telegram webhook update received")
        await dp.feed_update(bot, update)
    except Exception:
        logger.exception("Failed to process Telegram update")
        raise HTTPException(status_code=400, detail="Invalid update")
    return {"ok": True}


# Serve the Mini App from the same Render service, so frontend and API share one URL.
web_dir = Path(__file__).resolve().parent.parent / "web"
app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
