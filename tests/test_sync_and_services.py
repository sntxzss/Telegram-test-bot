from sqlalchemy import select

from app.database.models import OrderItem, Product, User
from app.services import cart_service, order_service
from app.services.order_service import CheckoutForm
from tests.conftest import OWNER_ID, ext_product


async def _products(sessionmaker) -> dict[int, Product]:
    async with sessionmaker() as s:
        return {p.external_id: p for p in (await s.scalars(select(Product))).all()}


async def test_sync_creates_and_updates_catalog(sync_service, source, sessionmaker):
    result = await sync_service.sync()
    assert result.ok and result.stats["added"] == 3
    products = await _products(sessionmaker)
    assert products[1].price == 417000 and products[1].category_id is not None
    assert products[1].images[0].endswith("1-1.webp") and products[1].specs == [["Потужність", "600 Вт"]]

    source.set_price(1, 430000)
    source.products = [p for p in source.products if p.external_id != 3]
    result = await sync_service.sync()
    assert result.stats == {"added": 0, "updated": 1, "deactivated": 1}
    products = await _products(sessionmaker)
    assert products[1].price == 430000
    assert products[3].is_active is False  # removed on site -> hidden, history kept


async def test_sync_failure_keeps_catalog_and_notifies_owner_once(sync_service, source, sessionmaker, tg):
    await sync_service.sync()
    source.fail = True
    r1 = await sync_service.sync()
    r2 = await sync_service.sync()
    assert not r1.ok and not r2.ok
    assert all(p.is_active for p in (await _products(sessionmaker)).values())
    warnings = [t for t in tg.sent(OWNER_ID) if "Не вдалося синхронізувати" in t]
    assert len(warnings) == 1
    source.fail = False
    assert (await sync_service.sync()).ok
    assert any("відновлено" in t for t in tg.sent(OWNER_ID))


async def test_empty_catalog_from_site_is_rejected(sync_service, source, sessionmaker):
    await sync_service.sync()
    source.products = []
    result = await sync_service.sync()
    assert not result.ok and "порожній" in result.error
    assert all(p.is_active for p in (await _products(sessionmaker)).values())


async def test_order_total_comes_from_server_and_items_are_snapshots(synced, sessionmaker, source):
    async with sessionmaker() as s:
        user = User(telegram_id=5, full_name="X")
        s.add(user)
        await s.commit()
        pid = (await _products(sessionmaker))[1].id
        await cart_service.add_to_cart(s, user.id, pid)
        await cart_service.add_to_cart(s, user.id, pid)
        check = await cart_service.verify_cart(s, user.id, synced)
        form = CheckoutForm("Іван Петренко", "+380671234567", "np_branch", "Львів", "№1")
        order, created = await order_service.create_order(s, user, form, check, "key-1", 1000)
        assert created and order.total_amount == 2 * 417000

        again, created_again = await order_service.create_order(s, user, form, check, "key-1", 1000)
        assert not created_again and again.id == order.id

    source.set_price(1, 999900)
    await synced.sync()
    async with sessionmaker() as s:
        item = await s.scalar(select(OrderItem))
        assert item.unit_price == 417000 and item.product_name == "Тестовий стабілізатор А"


async def test_verify_cart_drops_unavailable_items(synced, sessionmaker, source):
    async with sessionmaker() as s:
        user = User(telegram_id=6, full_name="Y")
        s.add(user)
        await s.commit()
        await cart_service.add_to_cart(s, user.id, (await _products(sessionmaker))[1].id)
    source.products = [ext_product(1, "Тестовий стабілізатор А", 417000, stock="outofstock")] + source.products[1:]
    async with sessionmaker() as s:
        check = await cart_service.verify_cart(s, user.id, synced)
    assert check.removed == ["Тестовий стабілізатор А"] and not check.lines
