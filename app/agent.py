from google import genai
from google.genai import types
from .config import get_settings

SYSTEM_PROMPT = """Ты NEXUS CORE, персональный AI-помощник внутри приложения NEXUS.
Отвечай по-русски, ясно и по делу. Ты можешь объяснять состояние доступных модулей,
но не утверждай, что выполнил действие, если backend его не выполнил.
Не проси присылать пароли, API-ключи и другие секреты. Не выдумывай данные пользователя.
Сейчас доступны инструменты: просмотр задач, создание задачи, просмотр заметок.
Для изменений используй только предоставленные приложением функции; не пытайся выполнять произвольный SQL.
"""

def ask_nexus(message: str, context: dict) -> str:
    settings = get_settings()
    if not settings.gemini_api_key:
        return "NEXUS CORE пока не подключён: добавь GEMINI_API_KEY в переменные окружения сервера."
    client = genai.Client(api_key=settings.gemini_api_key)
    prompt = f"{SYSTEM_PROMPT}\n\nСостояние приложения: {context}\n\nСообщение пользователя: {message}"
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.5, max_output_tokens=1200),
    )
    return response.text or "Не удалось получить ответ от модели."
