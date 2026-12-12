"""Cart operations and pre-checkout verification. Prices always come from the database
(synced from the website), never from the client."""

from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import CartItem
from app.database.repositories import carts as cart_repo
from app.database.repositories import catalog as catalog_repo
from app.services.sync_service import SyncService

MAX_QUANTITY = 99


@dataclass
class CartLine:
    item_id: int
    product_id: int
    product_external_id: int
    name: str
    sku: str
    quantity: int
    unit_price: int
    orderable: bool = True

    @property
    def total(self) -> int:
        return self.unit_price * self.quantity


@dataclass
class CartCheck:
    lines: list[CartLine] = field(default_factory=list)
    price_changes: list[tuple[str, int | None, int]] = field(default_factory=list)  # name, old, new
    removed: list[str] = field(default_factory=list)
    verified_online: bool = True

    @property
    def total(self) -> int:
        return sum(line.total for line in self.lines)

    @property
    def fingerprint(self) -> list[list[int]]:
        return [[line.product_id, line.quantity, line.unit_price] for line in self.lines]

    @property
    def has_changes(self) -> bool:
        return bool(self.price_changes or self.removed)


async def add_to_cart(session: AsyncSession, user_id: int, product_id: int) -> tuple[bool, str]:
    product = await catalog_repo.get_product(session, product_id)
    if product is None or not product.is_active:
        return False, "Цей товар більше недоступний."
    if not product.is_orderable:
        return False, "Цей товар зараз не можна замовити. Напишіть нам — підкажемо терміни."
    cart = await cart_repo.get_cart(session, user_id, create=True)
    item = next((i for i in cart.items if i.product_id == product_id), None)
    if item is None:
        cart.items.append(CartItem(product_id=product_id, quantity=1, price_seen=product.price))
        qty = 1
    else:
        if item.quantity >= MAX_QUANTITY:
            return False, f"Максимум {MAX_QUANTITY} шт. одного товару."
        item.quantity += 1
        qty = item.quantity
    await session.commit()
    return True, f"✅ Додано в кошик (у кошику: {qty} шт.)"


async def change_quantity(session: AsyncSession, user_id: int, item_id: int, delta: int) -> None:
    item = await cart_repo.get_item(session, user_id, item_id)
    if item is None:
        return
    item.quantity += delta
    if item.quantity <= 0:
        await session.delete(item)
    elif item.quantity > MAX_QUANTITY:
        item.quantity = MAX_QUANTITY
    await session.commit()


async def remove_item(session: AsyncSession, user_id: int, item_id: int) -> None:
    item = await cart_repo.get_item(session, user_id, item_id)
    if item is not None:
        await session.delete(item)
        await session.commit()


async def clear(session: AsyncSession, user_id: int) -> None:
    cart = await cart_repo.get_cart(session, user_id)
    if cart:
        await cart_repo.clear_cart(session, cart.id)
        await session.commit()


async def get_lines(session: AsyncSession, user_id: int) -> list[CartLine]:
    """Current cart contents with cached prices (for display)."""
    cart = await cart_repo.get_cart(session, user_id)
    if cart is None:
        return []
    return [
        CartLine(
            item_id=i.id,
            product_id=i.product_id,
            product_external_id=i.product.external_id,
            name=i.product.name,
            sku=i.product.sku,
            quantity=i.quantity,
            unit_price=i.product.price or 0,
            orderable=i.product.is_orderable,
        )
        for i in cart.items
    ]


async def verify_cart(session: AsyncSession, user_id: int, sync: SyncService | None) -> CartCheck:
    """Refresh prices/stock of cart products from the website, drop unavailable items
    and report price changes since the client last saw them."""
    cart = await cart_repo.get_cart(session, user_id)
    if cart is None or not cart.items:
        return CartCheck()
    online = True
    if sync is not None:
        # updates the Product objects of this session in place
        online = await sync.refresh_products(session, [i.product.external_id for i in cart.items])
    check = CartCheck(verified_online=online)
    for item in list(cart.items):
        product = item.product
        if not product.is_orderable:
            check.removed.append(product.name)
            await session.delete(item)
            continue
        if item.price_seen != product.price:
            check.price_changes.append((product.name, item.price_seen, product.price))
            item.price_seen = product.price
        check.lines.append(
            CartLine(
                item_id=item.id,
                product_id=product.id,
                product_external_id=product.external_id,
                name=product.name,
                sku=product.sku,
                quantity=item.quantity,
                unit_price=product.price,
            )
        )
    await session.commit()
    return check
