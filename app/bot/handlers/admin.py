"""Owner-only admin panel. Every handler in this router is guarded by IsOwner,
so other users can neither call commands nor press admin buttons."""

import logging
import math
from datetime import UTC, datetime, time

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.callbacks import AdminCb
from app.bot.filters import IsOwner
from app.bot.states import AdminInput
from app.bot.ui import show
from app.bot.views import admin_order_text
from app.config import Settings
from app.database.models import OrderStatus, Sender
from app.database.repositories import catalog as catalog_repo
from app.database.repositories import messages as message_repo
from app.database.repositories import orders as order_repo
from app.database.repositories import users as user_repo
from app.services import order_service
from app.services.notification_service import NotificationService
from app.services.sync_service import SyncService
from app.utils.formatting import e, fmt_dt, local_dt, money, status_label, truncate

logger = logging.getLogger(__name__)
router = Router(name="admin")
router.message.filter(IsOwner())
router.callback_query.filter(IsOwner())

PAGE_SIZE = 8
ADMIN_TEXT_INPUT = F.text & ~F.text.in_(kb.MENU_BUTTONS) & ~F.text.startswith("/")


async def _menu(event: Message | CallbackQuery, session: AsyncSession) -> None:
    counts = await order_repo.status_counts(session)
    await show(event, "🔐 <b>Меню власника</b>", kb.admin_menu_kb(counts.get(OrderStatus.NEW, 0)))


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await _menu(message, session)


@router.callback_query(AdminCb.filter(F.action == "menu"))
async def admin_menu(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await callback.answer()
    await _menu(callback, session)


@router.callback_query(AdminCb.filter(F.action == "cancel_input"))
async def cancel_input(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await callback.answer("Скасовано")
    await _menu(callback, session)


# ---- Orders -----------------------------------------------------------------------


@router.callback_query(AdminCb.filter(F.action == "list"))
async def orders_list(callback: CallbackQuery, callback_data: AdminCb, session: AsyncSession) -> None:
    await callback.answer()
    status = callback_data.value or None
    page = max(callback_data.page, 0)
    orders, total = await order_repo.list_orders(session, status=status, limit=PAGE_SIZE, offset=page * PAGE_SIZE)
    title = "📥 <b>Нові замовлення</b>" if status == OrderStatus.NEW else "📦 <b>Усі замовлення</b>"
    text = f"{title}\nВсього: {total}" if total else f"{title}\n\nЗамовлень немає."
    pages = max(1, math.ceil(total / PAGE_SIZE))
    await show(callback, text, kb.admin_orders_kb(orders, callback_data.value, page, pages))


@router.callback_query(AdminCb.filter(F.action == "order"))
async def order_card(callback: CallbackQuery, callback_data: AdminCb, session: AsyncSession, settings: Settings) -> None:
    order = await order_repo.get_order(session, callback_data.id)
    if order is None:
        await callback.answer("Замовлення не знайдено", show_alert=True)
        return
    await callback.answer()
    await show(callback, admin_order_text(order, settings.timezone), kb.admin_order_kb(order))


@router.callback_query(AdminCb.filter(F.action.in_({"st", "st_yes"})))
async def order_status(
    callback: CallbackQuery, callback_data: AdminCb, session: AsyncSession,
    settings: Settings, notifier: NotificationService,
) -> None:
    order = await order_repo.get_order(session, callback_data.id)
    if order is None:
        await callback.answer("Замовлення не знайдено", show_alert=True)
        return
    new_status = callback_data.value
    if new_status not in order_service.ALLOWED_TRANSITIONS.get(order.status, ()):
        await callback.answer(f"Неможливо: замовлення вже має статус «{status_label(order.status)}»", show_alert=True)
        await show(callback, admin_order_text(order, settings.timezone), kb.admin_order_kb(order))
        return
    # irreversible actions need a confirmation
    if callback_data.action == "st" and new_status in (OrderStatus.CANCELLED, OrderStatus.COMPLETED):
        await callback.answer()
        await show(
            callback,
            admin_order_text(order, settings.timezone) + f"\n\n❓ Змінити статус на «{status_label(new_status)}»?",
            kb.admin_confirm_status_kb(order, new_status),
        )
        return
    await order_service.change_status(session, order, new_status)
    text = order_service.CLIENT_STATUS_MESSAGES[new_status].format(n=order.order_number)
    delivered = await notifier.send(order.user.telegram_id, text, kb.client_reply_kb(order.id))
    await callback.answer(
        f"Статус: {status_label(new_status)}" + ("" if delivered else "\n⚠️ Клієнт не отримав сповіщення (бот заблоковано)"),
        show_alert=not delivered,
    )
    await show(callback, admin_order_text(order, settings.timezone), kb.admin_order_kb(order))


@router.callback_query(AdminCb.filter(F.action == "note"))
async def note_start(callback: CallbackQuery, callback_data: AdminCb, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(AdminInput.note)
    await state.update_data(order_id=callback_data.id)
    await callback.message.answer(
        "📝 Надішліть текст внутрішнього коментаря (клієнт його не побачить):", reply_markup=kb.admin_input_cancel_kb()
    )


@router.message(AdminInput.note, ADMIN_TEXT_INPUT)
async def note_save(message: Message, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    data = await state.get_data()
    await state.clear()
    order = await order_repo.get_order(session, data.get("order_id", 0))
    if order is None:
        await message.answer("Замовлення не знайдено.")
        return
    await order_service.add_internal_note(session, order, truncate(message.text, 1000), settings.timezone)
    await message.answer("✅ Коментар збережено.")
    await message.answer(admin_order_text(order, settings.timezone), reply_markup=kb.admin_order_kb(order))


@router.callback_query(AdminCb.filter(F.action == "search"))
async def search_start(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(AdminInput.search)
    await callback.message.answer(
        "🔎 Введіть номер замовлення (наприклад, 1001) або телефон клієнта:", reply_markup=kb.admin_input_cancel_kb()
    )


@router.message(AdminInput.search, ADMIN_TEXT_INPUT)
async def search_run(message: Message, state: FSMContext, session: AsyncSession) -> None:
    orders = await order_repo.search_orders(session, message.text)
    if not orders:
        await message.answer("Нічого не знайдено. Спробуйте ще раз:", reply_markup=kb.admin_input_cancel_kb())
        return
    await state.clear()
    await message.answer(f"🔎 Знайдено: {len(orders)}", reply_markup=kb.admin_orders_kb(orders, "", 0, 1))


# ---- Replies to clients ---------------------------------------------------------


@router.callback_query(AdminCb.filter(F.action == "reply"))
async def reply_start(callback: CallbackQuery, callback_data: AdminCb, state: FSMContext, session: AsyncSession) -> None:
    user = await user_repo.get_user(session, callback_data.id)
    if user is None:
        await callback.answer("Клієнта не знайдено", show_alert=True)
        return
    order_id = int(callback_data.value) if callback_data.value.isdigit() else 0
    order = await order_repo.get_order(session, order_id) if order_id else None
    await callback.answer()
    await state.set_state(AdminInput.reply)
    await state.update_data(user_id=user.id, order_id=order.id if order else 0)
    context = f" (замовлення №{order.order_number})" if order else ""
    await callback.message.answer(
        f"✍️ Напишіть повідомлення для клієнта <b>{e(user.full_name or user.telegram_id)}</b>{context}:",
        reply_markup=kb.admin_input_cancel_kb(),
    )


@router.message(AdminInput.reply, ADMIN_TEXT_INPUT)
async def reply_send(message: Message, state: FSMContext, session: AsyncSession, notifier: NotificationService) -> None:
    data = await state.get_data()
    await state.clear()
    user = await user_repo.get_user(session, data.get("user_id", 0))
    if user is None:
        await message.answer("Клієнта не знайдено.")
        return
    order = await order_repo.get_order(session, data["order_id"]) if data.get("order_id") else None
    context = f" (замовлення №{order.order_number})" if order else ""
    text = truncate(message.text, 3800)
    delivered = await notifier.send(
        user.telegram_id,
        f"💬 <b>Відповідь від менеджера ДІА-Н</b>{context}:\n\n{e(text)}",
        kb.client_reply_kb(order.id if order else None),
    )
    if delivered:
        await message_repo.add_message(session, user.id, Sender.OWNER, text, order.id if order else None)
        await message.answer("✅ Повідомлення доставлено клієнту.", reply_markup=kb.admin_back_kb())
    else:
        await message.answer(
            "⚠️ Не вдалося доставити повідомлення — можливо, клієнт заблокував бота."
            + (f"\nТелефон: {e(user.phone)}" if user.phone else ""),
            reply_markup=kb.admin_back_kb(),
        )


# ---- Clients & messages ---------------------------------------------------------


@router.callback_query(AdminCb.filter(F.action == "clients"))
async def clients(callback: CallbackQuery, callback_data: AdminCb, session: AsyncSession) -> None:
    await callback.answer()
    page = max(callback_data.page, 0)
    rows, total = await user_repo.list_clients(session, PAGE_SIZE, page * PAGE_SIZE)
    if not total:
        await show(callback, "👥 Клієнтів із замовленнями поки немає.", kb.admin_back_kb())
        return
    data = [(u.id, f"{u.checkout_name or u.full_name} · {u.phone or ''} · {cnt} зам.") for u, cnt, _ in rows]
    pages = max(1, math.ceil(total / PAGE_SIZE))
    await show(callback, f"👥 <b>Клієнти</b> ({total})", kb.admin_clients_kb(data, page, pages))


@router.callback_query(AdminCb.filter(F.action == "client"))
async def client_card(callback: CallbackQuery, callback_data: AdminCb, session: AsyncSession, settings: Settings) -> None:
    user = await user_repo.get_user(session, callback_data.id)
    if user is None:
        await callback.answer("Клієнта не знайдено", show_alert=True)
        return
    await callback.answer()
    orders, total = await order_repo.list_orders(session, user_id=user.id, limit=10, offset=0)
    lines = [
        f"👤 <b>{e(user.checkout_name or user.full_name or '—')}</b>",
        f"Telegram: <a href=\"tg://user?id={user.telegram_id}\">{e(user.full_name or user.telegram_id)}</a>"
        + (f" (@{e(user.username)})" if user.username else ""),
        f"Телефон: {e(user.phone or '—')}",
        f"З нами з: {fmt_dt(user.created_at, settings.timezone)[:10]}",
        f"Замовлень: {total}",
    ]
    await show(callback, "\n".join(lines), kb.admin_client_kb(user.id, orders))


@router.callback_query(AdminCb.filter(F.action == "msgs"))
async def messages_list(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    await callback.answer()
    threads = await message_repo.latest_threads(session)
    if not threads:
        await show(callback, "💬 Повідомлень від клієнтів поки немає.", kb.admin_back_kb())
        return
    waiting = sum(1 for m in threads if m.sender == Sender.CLIENT)
    data = [
        (
            m.user_id,
            f"{'🔴' if m.sender == Sender.CLIENT else '✅'} {m.user.full_name or m.user.telegram_id}: {m.message_text}",
        )
        for m in threads
    ]
    await show(
        callback,
        f"💬 <b>Повідомлення</b>\n🔴 — очікують відповіді: {waiting}\n\nОберіть розмову:",
        kb.admin_threads_kb(data),
    )


@router.callback_query(AdminCb.filter(F.action == "thread"))
async def thread_view(callback: CallbackQuery, callback_data: AdminCb, session: AsyncSession, settings: Settings) -> None:
    user = await user_repo.get_user(session, callback_data.id)
    if user is None:
        await callback.answer("Клієнта не знайдено", show_alert=True)
        return
    await callback.answer()
    msgs = await message_repo.thread(session, user.id)
    lines = [f"💬 <b>{e(user.full_name or user.telegram_id)}</b>", ""]
    for m in msgs:
        who = "👤 Клієнт" if m.sender == Sender.CLIENT else "🏭 Ви"
        lines.append(f"{who} · {fmt_dt(m.created_at, settings.timezone)}\n{e(truncate(m.message_text, 500))}\n")
    last_order = next((m.order_id for m in reversed(msgs) if m.order_id), None)
    await show(callback, truncate("\n".join(lines), 4000), kb.admin_thread_kb(user.id, last_order))


# ---- Stats, sync, settings ------------------------------------------------------


@router.callback_query(AdminCb.filter(F.action == "stats"))
async def stats(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    await callback.answer()
    counts = await order_repo.status_counts(session)
    now_local = local_dt(datetime.now(UTC), settings.timezone)
    midnight = datetime.combine(now_local.date(), time.min, tzinfo=now_local.tzinfo).astimezone(UTC)
    today_count, today_sum = await order_repo.totals_since(session, midnight)
    lines = ["📊 <b>Коротка статистика</b>", ""]
    for status in OrderStatus:
        lines.append(f"{status_label(status)}: <b>{counts.get(status, 0)}</b>")
    lines += ["", f"Сьогодні: <b>{today_count}</b> зам. на <b>{money(today_sum)}</b>", "<i>(без скасованих)</i>"]
    await show(callback, "\n".join(lines), kb.admin_back_kb())


@router.callback_query(AdminCb.filter(F.action == "sync"))
async def sync_now(callback: CallbackQuery, session: AsyncSession, sync_service: SyncService) -> None:
    await callback.answer("Синхронізація запущена…")
    await show(callback, "🔄 Синхронізуємо товари із сайтом…")
    result = await sync_service.sync(notify=False)
    if result.ok:
        s = result.stats
        text = (
            "✅ <b>Синхронізацію завершено</b>\n\n"
            f"Категорій: {result.categories}\nТоварів на сайті: {result.products}\n"
            f"Нових: {s.get('added', 0)} · Оновлено: {s.get('updated', 0)} · Прибрано: {s.get('deactivated', 0)}"
        )
    else:
        active = await catalog_repo.count_active_products(session)
        text = (
            f"❌ <b>Не вдалося синхронізувати</b>\n{e(result.error)}\n\n"
            f"Бот працює зі збереженими даними ({active} товарів)."
        )
    await show(callback, text, kb.admin_back_kb())


@router.callback_query(AdminCb.filter(F.action == "settings"))
async def settings_view(callback: CallbackQuery, session: AsyncSession, settings: Settings, sync_service: SyncService) -> None:
    await callback.answer()
    last = await catalog_repo.last_synced_at(session)
    active = await catalog_repo.count_active_products(session)
    lines = [
        "⚙️ <b>Налаштування</b>",
        "",
        f"Сайт: {e(settings.website_url)}",
        f"Автосинхронізація: кожні {settings.sync_interval_minutes} хв",
        f"Остання успішна синхронізація: {fmt_dt(last, settings.timezone) if last else '—'}",
        f"Товарів у каталозі бота: {active}",
    ]
    if sync_service.last_error:
        lines.append(f"⚠️ Остання помилка: {e(sync_service.last_error)}")
    lines += [
        f"Самовивіз: {e(settings.pickup_address) if settings.pickup_address else 'вимкнено'}",
        "",
        "<i>Контакти, адресу самовивозу та інтервал синхронізації можна змінити у змінних середовища "
        "(Secrets на Replit), після чого перезапустити бота.</i>",
    ]
    await show(callback, "\n".join(lines), kb.admin_back_kb())
