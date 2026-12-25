import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from google import genai
from google.genai import types
from .config import get_settings

SYSTEM_PROMPT = """Ты NEXUS AI, персональный ИИ-помощник пользователя в Telegram.
Отвечай на русском языке, если пользователь не попросил другой язык.
Будь живым, понятным, честным и полезным. Отвечай по существу, учитывай контекст переписки.
Не утверждай, что выполнял действия во внешних сервисах или имеешь доступ к устройству пользователя.
Не проси присылать пароли, API-ключи и другие секреты.
Если не знаешь ответ, прямо скажи об этом. """

def ask_via_nexus_bridge(message: str, context: dict) -> str:
    settings = get_settings()
    if not settings.nexus_bridge_url or not settings.nexus_bridge_token:
        raise RuntimeError("NEXUS bridge URL/token is not configured.")

    url = settings.nexus_bridge_url.rstrip("/") + "/v1/chat"
    user_id = context.get("telegram_id", "default")
    conversation_text = message[-10_000:]
    payload = json.dumps({
        "message": f"{SYSTEM_PROMPT}\n\nИстория диалога:\n{conversation_text}",
        "conversationId": f"nexus-{user_id}",
    }).encode("utf-8")
    request = Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {settings.nexus_bridge_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=130) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"NEXUS bridge returned HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Could not reach NEXUS bridge: {exc.reason}") from exc

    reply = result.get("reply") if isinstance(result, dict) else None
    if not isinstance(reply, str) or not reply.strip():
        raise RuntimeError("NEXUS bridge returned an empty or invalid reply.")
    return reply.strip()

def ask_nexus(message: str, context: dict, provider: str = "gemini", model: str | None = None) -> str:
    settings = get_settings()

    # When the bridge is configured, all NEXUS assistant requests use Codex + Xingchi.
    # Gemini remains available as a fallback for installations without bridge settings.
    if settings.nexus_bridge_url or settings.nexus_bridge_token:
        return ask_via_nexus_bridge(message, context)

    if not settings.gemini_api_key:
        raise RuntimeError(
            "Neither NEXUS bridge nor Gemini is configured. "
            "Set NEXUS_BRIDGE_URL and NEXUS_BRIDGE_TOKEN, or NEXUS_GEMINI_API_KEY."
        )
    client = genai.Client(api_key=settings.gemini_api_key)
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=f"{SYSTEM_PROMPT}\n\nИстория диалога:\n{message}",
        config=types.GenerateContentConfig(temperature=0.7, max_output_tokens=1500),
    )
    return response.text or "Не удалось получить ответ от Gemini."
