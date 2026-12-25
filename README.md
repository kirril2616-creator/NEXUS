# NEXUS AI

Персональное рабочее пространство в Telegram: Mini App + бот + FastAPI + PostgreSQL.

## Стек
- Python 3.11+
- FastAPI backend
- aiogram 3 Telegram bot
- Google Gemini API для обычного AI-чата
- Codex CLI + Xingchi Responses API для отдельного раздела Codex
- PostgreSQL для раздельной истории чатов
- Telegram Mini App: HTML/CSS/JavaScript

## Разделы
- **AI** — обычный чат NEXUS на Gemini.
- **Codex** — отдельный чат через официальный Codex CLI и Xingchi. У него собственная история, отдельные API-маршруты и отдельная таблица базы данных. Он не переключает и не перехватывает обычный Gemini-чат.
- **Задачи, заметки и Змейка** — существующие разделы рабочего пространства.

Codex запускается на сервере NEXUS в read-only sandbox. Он может анализировать код, объяснять архитектуру и генерировать решения, но не изменяет файлы или деплой напрямую.

## Локальный запуск
1. Установи Python 3.11+, Node.js 22+ и PostgreSQL.
2. Установи зависимости Python: `pip install -r requirements.txt`.
3. Установи Codex CLI: `npm install -g @openai/codex@0.180.0`.
4. Скопируй `.env.example` в `.env` и заполни переменные.
5. Запусти API: `uvicorn app.main:app --reload`.

## Переменные окружения
- `TELEGRAM_BOT_TOKEN` — токен Telegram-бота.
- `NEXUS_GEMINI_API_KEY` — ключ Gemini для обычного AI-раздела.
- `XINGCHI_API_KEY` — ключ Xingchi для Codex. Не добавляй его в GitHub и не отправляй в браузер.
- `CODEX_MODEL` — модель Codex, по умолчанию `gpt-6.3-astra`.
- `CODEX_REVIEW_MODEL` — review-модель, по умолчанию `gpt-6.3-astra`.
- `CODEX_CLI_PATH` — путь к Codex CLI, по умолчанию `codex`.
- `DATABASE_URL` — PostgreSQL URL. При старте NEXUS автоматически создаёт отдельную таблицу `nexus_codex_messages`.

## Render
Для существующего Web Service:
- Build Command: `bash render-build.sh`
- Start Command: `bash render-start.sh`
- Добавь секретную переменную `XINGCHI_API_KEY` непосредственно в Render.
- Добавь `CODEX_MODEL=gpt-6.3-astra` и `CODEX_REVIEW_MODEL=gpt-6.3-astra`.
- Сохрани существующие `DATABASE_URL`, `TELEGRAM_BOT_TOKEN` и `NEXUS_GEMINI_API_KEY`.

Скрипт сборки устанавливает Node.js 22, Codex CLI 0.180.0 и Python-зависимости. Скрипт запуска поднимает FastAPI на порту Render.

## API Codex
- `GET /api/codex/status` — статус конфигурации.
- `GET /api/codex/history` — история отдельного Codex-чата текущего Telegram-пользователя.
- `DELETE /api/codex/history` — очистка только истории Codex.
- `POST /api/codex/chat` — запрос к Codex.

Все маршруты защищены проверкой Telegram Mini App initData.

## Безопасность
- Xingchi API key хранится только в переменных окружения сервера.
- Конфигурация Codex создаётся в `~/.codex/config.toml` с правами `0600`.
- Codex работает в read-only sandbox.
- Истории Gemini и Codex физически разделены в PostgreSQL.
- Не включай DEV_MODE в публичном развёртывании. Для публичного сервера используй ALLOWED_TELEGRAM_IDS.
