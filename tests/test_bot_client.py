from sqlalchemy import select

from app.bot import keyboards as kb
from app.bot.callbacks import CartCb, CatCb, MyOrderCb, ProdCb
from app.database.models import CartItem, Message, OrderStatus
from tests.conftest import CLIENT_ID, OWNER_ID
from tests.helpers import add, all_orders, confirm, fill_checkout, product_id


async def test_start_shows_main_menu(client, tg):
    await client.send("/start")
    texts = tg.sent(CLIENT_ID)
    assert any("Вітаємо" in t for t in texts)
    send = [r for r in tg.requests if type(r).__name__ == "SendMessage"][-1]
    buttons = [b.text for row in send.reply_markup.keyboard for b in row]
    assert buttons == [kb.BTN_CATALOG, kb.BTN_CART, kb.BTN_ORDERS, kb.BTN_SUPPORT, kb.BTN_CONTACTS]


async def test_catalog_unavailable_when_empty(client, tg):
    await client.send(kb.BTN_CATALOG)
    assert any("тимчасово недоступний" in t for t in tg.sent(CLIENT_ID))


async def test_catalog_category_and_product(client, tg, synced, sessionmaker):
    await client.send(kb.BTN_CATALOG)
    assert any("Оберіть категорію" in t for t in tg.sent())
    markup = tg.requests[-1].reply_markup
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert any("Стабілізатори напруги (2)" in label for label in labels)

    await client.press(CatCb(id=1).pack())
    labels = [b.text for row in tg.requests[-1].reply_markup.inline_keyboard for b in row]
    assert any("Тестовий стабілізатор А — 4 170 грн" in label for label in labels)
    assert any(label.startswith("⏳") for label in labels)  # out of stock marked

    tg.clear()
    pid = await product_id(sessionmaker, 1)
    await client.press(ProdCb(action="open", id=pid).pack())
    photo = next(r for r in tg.requests if type(r).__name__ == "SendPhoto")
    assert photo.photo == "https://example.test/1-1.webp"
    assert "4 170 грн" in photo.caption and "В наявності" in photo.caption and "sku-1" in photo.caption
    labels = [b.text for row in photo.reply_markup.inline_keyboard for b in row]
    assert "🛒 Додати в кошик" in labels and "🖼 1/2" in labels and "⬅️ Назад до каталогу" in labels

    tg.clear()
    await client.press(ProdCb(action="info", id=pid).pack(), photo=True)
    assert any("Технічні характеристики" in t and "600 Вт" in t for t in tg.sent())


async def test_add_to_cart_change_quantity_remove(client, tg, synced, sessionmaker):
    await add(client, sessionmaker, 1, times=2)
    assert any("у кошику: 2 шт." in a for a in tg.alerts())

    await client.send(kb.BTN_CART)
    assert any("2 × 4 170 грн = <b>8 340 грн</b>" in t for t in tg.sent())

    async with sessionmaker() as s:
        item = await s.scalar(select(CartItem))
    await client.press(CartCb(action="dec", id=item.id).pack())
    async with sessionmaker() as s:
        assert (await s.get(CartItem, item.id)).quantity == 1
    await client.press(CartCb(action="del", id=item.id).pack())
    async with sessionmaker() as s:
        assert await s.get(CartItem, item.id) is None


async def test_out_of_stock_cannot_be_added(client, tg, synced, sessionmaker):
    await add(client, sessionmaker, 2)
    assert any("не можна замовити" in a for a in tg.alerts())
    async with sessionmaker() as s:
        assert await s.scalar(select(CartItem)) is None


async def test_full_checkout_creates_order_and_notifies_owner(client, tg, synced, sessionmaker):
    await add(client, sessionmaker, 1, times=2)
    await add(client, sessionmaker, 3)
    await fill_checkout(client)
    summary = tg.sent(CLIENT_ID)[-1]
    assert "Перевірте замовлення" in summary
    assert "Іван Петренко" in summary and "+380671234567" in summary
    assert "Нова пошта — відділення" in summary and "№12" in summary and "Львів" in summary
    assert "19 340 грн" in summary  # 2*4170 + 11000

    tg.clear()
    await confirm(client)
    orders = await all_orders(sessionmaker)
    assert len(orders) == 1
    order = orders[0]
    assert order.order_number == 1000 + order.id
    assert order.total_amount == 1934000 and order.status == OrderStatus.NEW and order.prices_verified

    client_texts = tg.sent(CLIENT_ID)
    assert any(f"Заявку №{order.order_number} отримано" in t for t in client_texts)
    assert not any("підтверджено" in t.lower() for t in client_texts)  # it is only a request

    owner_texts = tg.sent(OWNER_ID)
    assert any("НОВЕ ЗАМОВЛЕННЯ" in t and "Тестовий стабілізатор А" in t and "+380671234567" in t for t in owner_texts)
    owner_msg = next(r for r in tg.requests if getattr(r, "chat_id", None) == OWNER_ID)
    labels = [b.text for row in owner_msg.reply_markup.inline_keyboard for b in row]
    assert {"✅ Підтвердити", "📦 В обробку", "🚚 Відправлено", "❌ Скасувати", "💬 Написати клієнту"} <= set(labels)

    async with sessionmaker() as s:  # cart emptied
        assert await s.scalar(select(CartItem)) is None


async def test_price_changed_before_checkout_requires_confirmation(client, tg, synced, source, sessionmaker):
    await add(client, sessionmaker, 1)
    source.set_price(1, 450000)
    await client.press(CartCb(action="checkout").pack())
    text = tg.sent(CLIENT_ID)[-1]
    assert "<s>4 170 грн</s> → <b>4 500 грн</b>" in text
    labels = [b.text for row in tg.requests[-1].reply_markup.inline_keyboard for b in row]
    assert "✅ Продовжити за новими цінами" in labels


async def test_price_changed_during_checkout_is_rechecked_on_confirm(client, tg, synced, source, sessionmaker):
    await add(client, sessionmaker, 1)
    await fill_checkout(client)
    source.set_price(1, 500000)  # price changes while the summary is open
    tg.clear()
    await confirm(client)
    assert await all_orders(sessionmaker) == []
    assert any("5 000 грн" in t and "підтвердіть ще раз" in t for t in tg.sent(CLIENT_ID))
    await confirm(client)
    orders = await all_orders(sessionmaker)
    assert len(orders) == 1 and orders[0].total_amount == 500000


async def test_double_confirm_creates_single_order(client, tg, synced, sessionmaker):
    await add(client, sessionmaker, 1)
    await fill_checkout(client)
    await confirm(client)
    await confirm(client)
    assert len(await all_orders(sessionmaker)) == 1
    assert any("вже оформлено" in a for a in tg.alerts())


async def test_checkout_works_with_cached_prices_when_site_down(client, tg, synced, source, sessionmaker):
    await add(client, sessionmaker, 1)
    source.fail = True
    await fill_checkout(client)
    await confirm(client)
    orders = await all_orders(sessionmaker)
    assert len(orders) == 1 and not orders[0].prices_verified
    assert any("ціни взято з останньої синхронізації" in t for t in tg.sent(OWNER_ID))


async def test_invalid_input_is_rejected(client, tg, synced, sessionmaker):
    await add(client, sessionmaker, 1)
    await client.press(CartCb(action="checkout").pack())
    await client.send("Іван")
    assert "ім'я та прізвище" in tg.sent(CLIENT_ID)[-1]
    await client.send("Іван Петренко")
    await client.send("12345")
    assert "Не вдалося розпізнати номер" in tg.sent(CLIENT_ID)[-1]
    await client.send("067 123 45 67")
    assert "+380671234567" in tg.sent(CLIENT_ID)[-2]


async def test_my_orders_hides_internal_note_and_foreign_orders(client, stranger, tg, synced, sessionmaker):
    await add(client, sessionmaker, 1)
    await fill_checkout(client)
    await confirm(client)
    order = (await all_orders(sessionmaker))[0]
    async with sessionmaker() as s:
        o = await s.get(type(order), order.id)
        o.internal_note = "СЕКРЕТНА ПРИМІТКА"
        await s.commit()

    await client.send(kb.BTN_ORDERS)
    tg.clear()
    await client.press(MyOrderCb(action="open", id=order.id).pack())
    text = tg.sent(CLIENT_ID)[-1]
    assert f"№{order.order_number}" in text and "Очікує підтвердження" in text
    assert "СЕКРЕТНА" not in text

    tg.clear()
    await stranger.press(MyOrderCb(action="open", id=order.id).pack())
    assert "Замовлення не знайдено" in tg.alerts()
    assert not tg.sent()


async def test_support_message_is_forwarded_to_owner(client, tg, sessionmaker):
    await client.send("/start")
    await client.send(kb.BTN_SUPPORT)
    tg.clear()
    await client.send("Чи підійде СН-600 для котла?")
    owner = tg.sent(OWNER_ID)
    assert any("Чи підійде СН-600" in t and str(CLIENT_ID) in t and "Іван Петренко" in t for t in owner)
    async with sessionmaker() as s:
        assert (await s.scalar(select(Message))).message_text == "Чи підійде СН-600 для котла?"


async def test_free_text_asks_before_forwarding(client, tg):
    await client.send("Добрий день, маю питання")
    assert "Надіслати це повідомлення менеджеру?" in tg.sent(CLIENT_ID)[-1]
    assert not tg.sent(OWNER_ID)
    from app.bot.callbacks import SupportCb

    await client.press(SupportCb(action="send_free").pack())
    assert any("маю питання" in t for t in tg.sent(OWNER_ID))


async def test_state_survives_restart(client, tg, synced, sessionmaker, settings, notifier, sync_service, bot):
    """FSM is stored in the DB: a new dispatcher (bot restart) continues the dialog."""
    from app.bot.setup import build_dispatcher
    from app.database.fsm_storage import DbStorage

    await add(client, sessionmaker, 1)
    await client.press(CartCb(action="checkout").pack())
    client.dp = build_dispatcher(settings, sessionmaker, sync_service, notifier, DbStorage(sessionmaker))
    await client.send("Іван Петренко")
    assert "номер телефону" in tg.sent(CLIENT_ID)[-1]
