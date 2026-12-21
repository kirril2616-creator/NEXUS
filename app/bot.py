import asyncio
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message, WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
from .config import get_settings

async def main():
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    bot = Bot(settings.telegram_bot_token)
    dp = Dispatcher()
    @dp.message(CommandStart())
    async def start(message: Message):
        if settings.allowed_ids and message.from_user.id not in settings.allowed_ids:
            await message.answer("Доступ к NEXUS для этого аккаунта не открыт.")
            return
        await message.answer(
            "NEXUS AI запущен. Открой рабочее пространство кнопкой ниже.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Открыть NEXUS", web_app=WebAppInfo(url="https://YOUR-MINI-APP-URL.pages.dev"))
            ]])
        )
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
