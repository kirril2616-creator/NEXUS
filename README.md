# NEXUS AI

Персональное рабочее пространство в Telegram: Mini App + бот + FastAPI + Gemini + PostgreSQL.

## Стек
- Python 3.11+
- FastAPI backend
- aiogram 3 Telegram bot
- Google Gemini API через официальный SDK
- SQLAlchemy 2, PostgreSQL (SQLite для локального запуска)
- Telegram Mini App: HTML/CSS/JavaScript

## Локальный запуск
1. Установи зависимости: `pip install -r requirements.txt`.
2. Скопируй `.env.example` в `.env` и заполни переменные.
3. Запусти API: `uvicorn app.main:app --reload`.
4. Запусти бота отдельно: `python -m app.bot`.
5. Для Telegram Mini App нужен публичный HTTPS URL для папки `web`; настрой его в BotFather и замени URL в `app/bot.py`.

## Переменные окружения
См. `.env.example`. Никогда не коммить настоящий `.env`, токен бота или Gemini API key.

## Текущий MVP
- Проверка здоровья API
- Telegram initData HMAC validation
- Ограничение доступа по Telegram ID (если задан allowlist)
- Задачи: создание, просмотр, переключение статуса, удаление
- Заметки: создание и просмотр
- NEXUS CORE: Gemini-ответы с контекстом состояния приложения

## Следующий этап
Подключить tool calling, чтобы CORE мог безопасно выполнять операции с задачами и заметками, а затем добавить расписание, аналитику и мониторинг.

## Важно
Пока CORE получает контекст состояния и отвечает на вопросы. Управление задачами через естественный язык (tool calling) будет следующим этапом. Не включай DEV_MODE в публичном развёртывании. Для публичного сервера задай APP_SECRET и ALLOWED_TELEGRAM_IDS.
