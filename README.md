# NEXUS AI

Персональное рабочее пространство в Telegram: Mini App + бот + FastAPI + PostgreSQL.

## Разделы
- **Диалог** — обычный NEXUS AI с Gemini, Mistral, Groq и Vaaya.
- **Codex** — отдельное пространство с официальным Codex CLI через Xingchi (`gpt-6.3-astra`). У него отдельный интерфейс, собственная локальная история и изолированная рабочая копия репозитория.
- **Image Lab, Games, Календарь, Задачи и Заметки** — остальные инструменты NEXUS.

Codex убран из переключателя моделей обычного диалога. Его запросы идут только через отдельный раздел и отдельный API-маршрут `/api/codex/run`. Основной AI-чат продолжает работать независимо от Codex.

## Архитектура Codex
`NEXUS Mini App → NEXUS API → внутренний Codex Worker → Codex CLI → Xingchi Responses API`

Codex Worker находится в этом же GitHub-репозитории, но работает отдельным внутренним Render Web Service, чтобы тяжёлые процессы Codex не перегружали основной бесплатный NEXUS-сервис. Каждый Telegram-пользователь получает отдельную рабочую копию ветки `codex-agent-integration`. Изменения сохраняются в PostgreSQL как patch и не отправляются в GitHub автоматически.

## Стек
- Python 3.11+
- FastAPI backend, aiogram 3
- Gemini API для обычного AI-диалога
- Codex CLI 0.180.0 + Xingchi Responses API для Codex
- PostgreSQL для истории и сохранения рабочих копий
- Telegram Mini App: HTML/CSS/JavaScript

## Render: основной NEXUS
Сохрани существующие переменные окружения и добавь:
- `CODEX_WORKER_URL`: HTTPS URL внутреннего Codex Worker без завершающего слеша.
- `NEXUS_CODEX_WORKER_TOKEN`: длинный случайный секрет, совпадающий с токеном worker-сервиса.

Основной NEXUS сервис не хранит Xingchi API key.

## Render: Codex Worker
Используй существующий Docker Web Service из этого же репозитория:
- Branch: `codex-agent-integration`
- Dockerfile path: `codex_worker/Dockerfile`
- Health check: `/health`

Обязательные переменные:
- `XINGCHI_API_KEY`: API-ключ Xingchi, только на worker-сервисе.
- `NEXUS_CODEX_WORKER_TOKEN`: тот же секрет, что на основном NEXUS.
- `DATABASE_URL`: та же PostgreSQL база, что у основного NEXUS.

Необязательные:
- `CODEX_MODEL=gpt-6.3-astra`
- `CODEX_REVIEW_MODEL=gpt-6.3-astra`
- `CODEX_BASE_BRANCH=codex-agent-integration`
- `CODEX_TIMEOUT_SECONDS=600`

Worker автоматически создаёт конфигурацию Xingchi в `CODEX_HOME/config.toml` с правами `0600`. См. [codex_worker/README.md](codex_worker/README.md).

## API Codex
- `GET /api/codex/status` — проверка worker и доступности Xingchi.
- `POST /api/codex/run` — запуск задачи в отдельной рабочей копии.

Оба маршрута защищены Telegram Mini App initData. Внутренний worker дополнительно защищён общим секретным токеном.

## Безопасность и ограничения
- Xingchi API key хранится только в переменных окружения Codex Worker.
- Секреты не передаются в браузер и не отправляются основному NEXUS сервису.
- Codex работает в отдельной копии репозитория под отдельным Unix UID с политикой `externalSandbox`; секреты Xingchi и БД не передаются процессу Codex.
- В чате показываются изменения только от текущего запроса. Полный накопленный patch рабочей копии отдельно сохраняется в PostgreSQL и не обрезается коротким лимитом вывода команд.
- Git-команды выполняются в очищенном окружении от имени владельца рабочей копии; конфиг и временная папка защищены от подмены символическими ссылками.
- Перед переносом изменений в основную ветку нужно проверить diff.
- Не включай DEV_MODE в публичном развёртывании. Для публичного сервера используй ALLOWED_TELEGRAM_IDS.
