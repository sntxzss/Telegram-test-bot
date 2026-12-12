from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot import keyboards as kb
from app.bot.callbacks import MenuCb
from app.bot.views import contacts_text
from app.config import Settings

router = Router(name="start")

GREETING = (
    "Вітаємо! 👋 Це бот компанії <b>{company}</b> — українського виробника електротехніки.\n\n"
    "Тут ви можете:\n"
    "🛍 переглянути товари та ціни\n"
    "🛒 оформити замовлення\n"
    "💬 поставити питання менеджеру\n\n"
    "Оберіть розділ у меню нижче 👇"
)


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message, state: FSMContext, settings: Settings) -> None:
    await state.clear()
    await message.answer(GREETING.format(company=settings.company_name), reply_markup=kb.main_menu())


@router.message(Command("myid"))
async def cmd_myid(message: Message) -> None:
    await message.answer(
        f"Ваш Telegram ID: <code>{message.from_user.id}</code>\n\n"
        "Його вказують у налаштуваннях бота як OWNER_TELEGRAM_ID, щоб отримати доступ до меню власника."
    )


@router.message(F.text == kb.BTN_CONTACTS)
async def contacts(message: Message, state: FSMContext, settings: Settings) -> None:
    await state.clear()
    await message.answer(contacts_text(settings), reply_markup=kb.contacts_kb(settings.website_url))


@router.callback_query(MenuCb.filter(F.action == "home"))
async def home(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await callback.message.answer("Головне меню 👇", reply_markup=kb.main_menu())
