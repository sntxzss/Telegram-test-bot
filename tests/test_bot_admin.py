from sqlalchemy import select

from app.bot.callbacks import AdminCb
from app.database.models import Message, Order, OrderHistory, OrderStatus, Sender
from tests.conftest import CLIENT_ID, OWNER_ID, STRANGER_ID
from tests.helpers import _reset_throttle, add, all_orders, confirm, fill_checkout


async def _place_order(client, sessionmaker) -> Order:
    await add(client, sessionmaker, 1)
    await fill_checkout(client)
    await confirm(client)
    return (await all_orders(sessionmaker))[-1]


async def test_stranger_has_no_admin_access(stranger, tg, synced, client, sessionmaker):
    order = await _place_order(client, sessionmaker)
    tg.clear()
    await stranger.send("/admin")
    assert not any("Меню власника" in t for t in tg.sent())
    for cb in (
        AdminCb(action="menu"),
        AdminCb(action="list"),
        AdminCb(action="order", id=order.id),
        AdminCb(action="st_yes", id=order.id, value=OrderStatus.CANCELLED),
        AdminCb(action="stats"),
        AdminCb(action="reply", id=1),
    ):
        await stranger.press(cb.pack())
        _reset_throttle(stranger)
    # no order data leaked, nothing changed
    assert not any("ЗАМОВЛЕННЯ" in t or "+380" in t or "статистика" in t for t in tg.sent())
    assert (await all_orders(sessionmaker))[0].status == OrderStatus.NEW


async def test_admin_disabled_without_owner_id(stranger, tg, settings):
    settings.owner_telegram_id = 0
    await stranger.send("/admin")
    assert not any("Меню власника" in t for t in tg.sent(STRANGER_ID))


async def test_owner_menu(owner, tg):
    await owner.send("/admin")
    msg = tg.requests[-1]
    assert "Меню власника" in msg.text
    labels = [b.text for row in msg.reply_markup.inline_keyboard for b in row]
    for expected in ("📥 Нові замовлення (0)", "📦 Усі замовлення", "👥 Клієнти", "💬 Повідомлення",
                     "📊 Коротка статистика", "🔄 Синхронізація товарів", "⚙️ Налаштування"):
        assert expected in labels


async def test_status_change_notifies_client_and_records_history(owner, client, tg, synced, sessionmaker):
    order = await _place_order(client, sessionmaker)
    tg.clear()
    await owner.press(AdminCb(action="st", id=order.id, value=OrderStatus.CONFIRMED).pack())
    assert any(f"замовлення №{order.order_number} підтверджено" in t for t in tg.sent(CLIENT_ID))
    async with sessionmaker() as s:
        assert (await s.get(Order, order.id)).status == OrderStatus.CONFIRMED
        hist = (await s.scalars(select(OrderHistory).where(OrderHistory.order_id == order.id))).all()
        assert [(h.old_status, h.new_status) for h in hist] == [(None, "new"), ("new", "confirmed")]


async def test_cancel_requires_confirmation(owner, client, tg, synced, sessionmaker):
    order = await _place_order(client, sessionmaker)
    tg.clear()
    await owner.press(AdminCb(action="st", id=order.id, value=OrderStatus.CANCELLED).pack())
    assert (await all_orders(sessionmaker))[0].status == OrderStatus.NEW
    assert not tg.sent(CLIENT_ID)
    await owner.press(AdminCb(action="st_yes", id=order.id, value=OrderStatus.CANCELLED).pack())
    assert (await all_orders(sessionmaker))[0].status == OrderStatus.CANCELLED
    assert any("скасовано" in t for t in tg.sent(CLIENT_ID))


async def test_invalid_transition_rejected(owner, client, tg, synced, sessionmaker):
    order = await _place_order(client, sessionmaker)
    await owner.press(AdminCb(action="st_yes", id=order.id, value=OrderStatus.COMPLETED).pack())
    assert (await all_orders(sessionmaker))[0].status == OrderStatus.NEW


async def test_owner_reply_reaches_client(owner, client, tg, synced, sessionmaker):
    order = await _place_order(client, sessionmaker)
    async with sessionmaker() as s:
        user_id = (await s.get(Order, order.id)).user_id
    await owner.press(AdminCb(action="reply", id=user_id, value=str(order.id)).pack())
    tg.clear()
    await owner.send("Доброго дня! Товар є, відправимо завтра.")
    client_msgs = tg.sent(CLIENT_ID)
    assert any("Відповідь від менеджера" in t and f"№{order.order_number}" in t and "відправимо завтра" in t for t in client_msgs)
    assert any("доставлено" in t for t in tg.sent(OWNER_ID))
    async with sessionmaker() as s:
        msg = await s.scalar(select(Message).where(Message.sender == Sender.OWNER))
        assert msg.order_id == order.id


async def test_reply_to_blocked_client_reports_failure(owner, client, tg, synced, sessionmaker):
    order = await _place_order(client, sessionmaker)
    async with sessionmaker() as s:
        user_id = (await s.get(Order, order.id)).user_id
    tg.fail_for_chat.add(CLIENT_ID)
    await owner.press(AdminCb(action="reply", id=user_id).pack())
    await owner.send("Привіт")
    assert any("Не вдалося доставити" in t for t in tg.sent(OWNER_ID))


async def test_internal_note_and_search(owner, client, tg, synced, sessionmaker):
    order = await _place_order(client, sessionmaker)
    await owner.press(AdminCb(action="note", id=order.id).pack())
    await owner.send("Передзвонити після 14:00")
    async with sessionmaker() as s:
        assert "Передзвонити після 14:00" in (await s.get(Order, order.id)).internal_note

    for query in (str(order.order_number), "067-123-45-67"):
        await owner.press(AdminCb(action="search").pack())
        _reset_throttle(owner)
        tg.clear()
        await owner.send(query)
        assert "Знайдено: 1" in tg.sent(OWNER_ID)[-1], query


async def test_stats(owner, client, tg, synced, sessionmaker):
    await _place_order(client, sessionmaker)
    tg.clear()
    await owner.press(AdminCb(action="stats").pack())
    text = tg.sent(OWNER_ID)[-1]
    assert "Очікує підтвердження: <b>1</b>" in text
    assert "Сьогодні: <b>1</b> зам. на <b>4 170 грн</b>" in text


async def test_manual_sync_failure_keeps_catalog(owner, tg, synced, source, sessionmaker):
    source.fail = True
    await owner.press(AdminCb(action="sync").pack())
    text = tg.sent(OWNER_ID)[-1]
    assert "Не вдалося синхронізувати" in text and "3 товарів" in text


async def test_clients_and_messages_views(owner, client, tg, synced, sessionmaker):
    await _place_order(client, sessionmaker)
    from app.bot import keyboards as kb

    await client.send(kb.BTN_SUPPORT)
    await client.send("Питання")
    tg.clear()
    await owner.press(AdminCb(action="clients").pack())
    labels = [b.text for row in tg.requests[-1].reply_markup.inline_keyboard for b in row]
    assert any("Іван Петренко" in label and "1 зам." in label for label in labels)
    await owner.press(AdminCb(action="msgs").pack())
    assert "очікують відповіді: 1" in tg.sent(OWNER_ID)[-1]
