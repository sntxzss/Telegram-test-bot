from sqlalchemy import select

from app.bot import keyboards as kb
from app.bot.callbacks import CartCb, CheckoutCb, ProdCb
from app.database.models import Order, Product


async def product_id(sessionmaker, external_id: int) -> int:
    async with sessionmaker() as s:
        return await s.scalar(select(Product.id).where(Product.external_id == external_id))


async def all_orders(sessionmaker) -> list[Order]:
    async with sessionmaker() as s:
        return list((await s.scalars(select(Order).order_by(Order.id))).all())


async def add(client, sessionmaker, external_id: int, times: int = 1) -> None:
    pid = await product_id(sessionmaker, external_id)
    for _ in range(times):
        await client.press(ProdCb(action="add", id=pid).pack())
        _reset_throttle(client)  # simulate presses spaced in time, not a double tap


def _reset_throttle(client) -> None:
    for mw in client.dp.callback_query.outer_middleware._middlewares:
        if hasattr(mw, "_last"):
            mw._last.clear()


async def fill_checkout(client) -> None:
    await client.press(CartCb(action="checkout").pack())
    await client.send("іван петренко")
    await client.send_contact("380671234567")
    await client.press(CheckoutCb(action="delivery", value="np_branch").pack())
    await client.send("Львів")
    await client.send("12")
    await client.send(kb.BTN_NO_COMMENT)


async def confirm(client) -> None:
    _reset_throttle(client)
    await client.press(CheckoutCb(action="confirm").pack())
