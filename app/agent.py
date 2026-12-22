from google import genai
from google.genai import types
from .config import get_settings

SYSTEM_PROMPT = """Ты NEXUS AI, персональный ИИ-помощник пользователя в Telegram.
Отвечай на русском языке, если пользователь не попросил другой язык.
Будь живым, понятным, честным и полезным. Отвечай по существу, учитывай контекст переписки.
Не утверждай, что выполнял действия во внешних сервисах или имеешь доступ к устройству пользователя.
Не проси присылать пароли, API-ключи и другие секреты.
Если не знаешь ответ, прямо скажи об этом. """

def ask_nexus(message: str, context: dict, provider: str = "gemini", model: str | None = None) -> str:
    settings = get_settings()
    if not settings.gemini_api_key:
        raise RuntimeError("Gemini не подключён. Добавь NEXUS_GEMINI_API_KEY в переменные окружения сервера.")
    client = genai.Client(api_key=settings.gemini_api_key)
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=f"{SYSTEM_PROMPT}\\n\\nИстория диалога:\\n{message}",
        config=types.GenerateContentConfig(temperature=0.7, max_output_tokens=1500),
    )
    return response.text or "Не удалось получить ответ от Gemini."
