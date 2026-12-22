from google import genai
from google.genai import types
from openai import OpenAI
from .config import get_settings

SYSTEM_PROMPT = """Ты NEXUS AI, персональный ИИ-помощник пользователя в Telegram.
Отвечай на русском языке, если пользователь не попросил другой язык.
Будь живым, понятным, честным и полезным. Отвечай по существу, учитывай контекст переписки.
Не утверждай, что выполнял действия во внешних сервисах или имеешь доступ к устройству пользователя.
Не проси присылать пароли, API-ключи и другие секреты.
Если не знаешь ответ, прямо скажи об этом. """

OPENAI_MODELS = {"gpt-6.3-astra", "gpt-6.1-terra", "gpt-6-luna"}

def ask_nexus(message: str, context: dict, provider: str = "gemini", model: str | None = None) -> str:
    settings = get_settings()
    prompt = f"История диалога:\n{message}"
    if provider == "openai":
        if not settings.openai_api_key:
            raise RuntimeError("OpenAI не подключён. Добавь NEXUS_OPENAI_API_KEY в переменные окружения Render.")
        selected_model = model if model in OPENAI_MODELS else "gpt-6.1-terra"
        client = OpenAI(api_key=settings.openai_api_key)
        response = client.responses.create(model=selected_model, instructions=SYSTEM_PROMPT, input=prompt, max_output_tokens=1500)
        return response.output_text or "Не удалось получить ответ от OpenAI."
    if provider != "gemini":
        raise ValueError("Неизвестный AI-провайдер.")
    if not settings.gemini_api_key:
        raise RuntimeError("Gemini не подключён. Добавь API-ключ в переменные окружения сервера.")
    client = genai.Client(api_key=settings.gemini_api_key)
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=f"{SYSTEM_PROMPT}\n\n{prompt}",
        config=types.GenerateContentConfig(temperature=0.7, max_output_tokens=1500),
    )
    return response.text or "Не удалось получить ответ от Gemini."
