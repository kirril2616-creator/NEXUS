import httpx
from google import genai
from google.genai import types
from .config import get_settings

SYSTEM_PROMPT = """Ты NEXUS AI, персональный ИИ-помощник пользователя в Telegram.
Отвечай на русском языке, если пользователь не попросил другой язык.
Будь живым, понятным, честным и полезным. Отвечай по существу, учитывай контекст переписки.
Не утверждай, что выполнял действия во внешних сервисах или имеешь доступ к устройству пользователя.
Не проси присылать пароли, API-ключи и другие секреты.
Если не знаешь ответ, прямо скажи об этом. """

def ask_nexus(message: str, context: dict, provider: str = "gemini", model: str | None = None, images: list[tuple[str, bytes]] | None = None) -> str:
    settings = get_settings()
    if provider == "mistral":
        return "Иди нахуй, плати дань и пользуйся."
        if not settings.mistral_api_key:
            raise RuntimeError("Mistral не подключён. Добавь MISTRAL_API_KEY в переменные окружения Render.")
        if images:
            raise RuntimeError("Отправка изображений через Mistral пока не поддерживается. Переключись на Gemini.")
        response = httpx.post(
            "https://api.mistral.ai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.mistral_api_key}", "Content-Type": "application/json"},
            json={
                "model": model or settings.mistral_model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": message},
                ],
                "temperature": 0.7,
                "max_tokens": 1500,
            },
            timeout=90.0,
        )
        response.raise_for_status()
        payload = response.json()
        return payload["choices"][0]["message"]["content"] or "Mistral вернул пустой ответ."
    if not settings.gemini_api_key:
        raise RuntimeError("Gemini не подключён. Добавь NEXUS_GEMINI_API_KEY в переменные окружения сервера.")
    client = genai.Client(api_key=settings.gemini_api_key)
    parts = [types.Part(text=f"{SYSTEM_PROMPT}\\n\\nИстория диалога:\\n{message}")]
    for mime_type, image_bytes in (images or []):
        parts.append(types.Part.from_bytes(data=image_bytes, mime_type=mime_type))
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=[types.Content(role="user", parts=parts)],
        config=types.GenerateContentConfig(temperature=0.7, max_output_tokens=1500),
    )
    return response.text or "Не удалось получить ответ от Gemini."
