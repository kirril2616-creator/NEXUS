import httpx
from google import genai
from google.genai import types
from .config import get_settings
import json

SYSTEM_PROMPT = """Ты NEXUS AI, персональный ИИ-помощник пользователя в Telegram.
Отвечай на русском языке, если пользователь не попросил другой язык.
Будь живым, понятным, честным и полезным. Отвечай по существу, учитывай контекст переписки.
Не утверждай, что выполнял действия во внешних сервисах или имеешь доступ к устройству пользователя.
Не проси присылать пароли, API-ключи и другие секреты.
Если не знаешь ответ, прямо скажи об этом. """

def ask_nexus(message: str, context: dict, provider: str = "gemini", model: str | None = None, images: list[tuple[str, bytes]] | None = None) -> str:
    settings = get_settings()
    if provider == "zai":
        if not settings.zai_api_key:
            raise RuntimeError("Z.ai не подключён. Добавь NEXUS_ZAI_API_KEY в переменные окружения Render.")
        if images:
            raise RuntimeError("Отправка изображений через Z.ai пока не включена. Переключись на Gemini.")
        response = httpx.post(
            "https://api.z.ai/api/paas/v4/chat/completions",
            headers={"Authorization": f"Bearer {settings.zai_api_key}", "Content-Type": "application/json"},
            json={
                "model": model or settings.zai_model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": message},
                ],
                "temperature": 0.7,
                "max_tokens": 1500,
            },
            timeout=90.0,
        )
        if response.is_error:
            try:
                error_payload = response.json()
                detail = (
                    error_payload.get("error", {}).get("message")
                    if isinstance(error_payload.get("error"), dict)
                    else error_payload.get("message")
                ) or error_payload.get("msg") or response.text
            except ValueError:
                detail = response.text
            detail = str(detail).strip()[:500] or "Подробности ошибки не предоставлены."
            if response.status_code == 429:
                raise RuntimeError(
                    f"Z.ai ограничил запросы (HTTP 429): {detail} "
                    "Проверь лимиты и доступную квоту в кабинете Z.ai."
                )
            raise RuntimeError(f"Ошибка Z.ai API (HTTP {response.status_code}): {detail}")
        payload = response.json()
        return payload["choices"][0]["message"]["content"] or "Z.ai вернул пустой ответ."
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


CALENDAR_FUNCTIONS = [
    types.FunctionDeclaration(
        name="list_events",
        description="Показать события календаря пользователя. Используй перед изменением или удалением, если событие не идентифицировано.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={
            "from_date": types.Schema(type=types.Type.STRING, description="Начало диапазона YYYY-MM-DD, необязательно"),
            "to_date": types.Schema(type=types.Type.STRING, description="Конец диапазона YYYY-MM-DD, необязательно"),
        }),
    ),
    types.FunctionDeclaration(
        name="create_event",
        description="Создать событие в календаре. Вызывай только если известны название и конкретная дата и время. Не выдумывай недостающие детали.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={
            "title": types.Schema(type=types.Type.STRING),
            "start_at": types.Schema(type=types.Type.STRING, description="Локальная дата и время ISO YYYY-MM-DDTHH:MM"),
            "end_at": types.Schema(type=types.Type.STRING, description="Необязательное локальное время окончания ISO"),
            "description": types.Schema(type=types.Type.STRING),
        }, required=["title", "start_at"]),
    ),
    types.FunctionDeclaration(
        name="update_event",
        description="Изменить существующее событие по ID. Сначала найди событие через list_events, если ID неизвестен.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={
            "event_id": types.Schema(type=types.Type.INTEGER),
            "title": types.Schema(type=types.Type.STRING),
            "start_at": types.Schema(type=types.Type.STRING),
            "end_at": types.Schema(type=types.Type.STRING),
            "description": types.Schema(type=types.Type.STRING),
            "clear_end": types.Schema(type=types.Type.BOOLEAN),
        }, required=["event_id"]),
    ),
    types.FunctionDeclaration(
        name="delete_event",
        description="Удалить событие по ID. Сначала найди событие через list_events, если ID неизвестен. Удаляй только при ясной просьбе пользователя.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={
            "event_id": types.Schema(type=types.Type.INTEGER),
        }, required=["event_id"]),
    ),
]

def calendar_model_request(message: str, local_now: str, events: list[dict]):
    settings = get_settings()
    if not settings.gemini_api_key:
        raise RuntimeError("Gemini не подключён.")
    client = genai.Client(api_key=settings.gemini_api_key)
    prompt = (
        SYSTEM_PROMPT
        + "\nУ тебя есть инструменты управления календарём NEXUS. Используй их, когда пользователь просит посмотреть, создать, изменить или удалить событие. "
        + "Выполняй действие только если его прямо просит последнее сообщение пользователя; не повторяй операции из истории. "
        + "Не заявляй об успешном действии до результата инструмента. Если дата или время неоднозначны, задай уточнение. "
        + "Вычисляй относительные даты относительно текущего локального времени. Не создавай дубликаты. "
        + f"Текущее локальное время пользователя: {local_now}. События для контекста: {json.dumps(events, ensure_ascii=False)}. "
        + "\nИстория и сообщение пользователя: " + message
    )
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.3, max_output_tokens=850,
            tools=[types.Tool(function_declarations=CALENDAR_FUNCTIONS)],
        ),
    )
    calls = []
    for candidate in (response.candidates or []):
        for part in (candidate.content.parts if candidate.content else []):
            call = getattr(part, "function_call", None)
            if call:
                calls.append({"name": call.name, "args": dict(call.args or {})})
    return response, calls

def calendar_model_finish(original_response, results: list[dict]) -> str:
    settings = get_settings()
    client = genai.Client(api_key=settings.gemini_api_key)
    function_parts = [
        types.Part.from_function_response(name=item["name"], response={"result": item["result"]})
        for item in results
    ]
    contents = [
        original_response.candidates[0].content,
        types.Content(role="user", parts=function_parts),
    ]
    response = client.models.generate_content(
        model=settings.gemini_model, contents=contents,
        config=types.GenerateContentConfig(temperature=0.4, max_output_tokens=650),
    )
    return response.text or "Операция с календарём обработана."
