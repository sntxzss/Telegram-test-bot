"""All keyboards. Button texts are in Ukrainian."""

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot.callbacks import AdminCb, CartCb, CatCb, CheckoutCb, MenuCb, MyOrderCb, ProdCb, SupportCb
from app.database.models import Category, Order, OrderStatus, Product
from app.services.cart_service import CartLine
from app.services.order_service import ALLOWED_TRANSITIONS
from app.utils.formatting import DELIVERY_METHODS, fmt_dt, money, status_label, truncate

# ---- Main menu (reply keyboard) ------------------------------------------------

BTN_CATALOG = "🛍 Каталог товарів"
BTN_CART = "🛒 Кошик"
BTN_ORDERS = "📦 Мої замовлення"
BTN_SUPPORT = "💬 Консультація"
BTN_CONTACTS = "📞 Контакти"
BTN_CANCEL_CHECKOUT = "❌ Скасувати оформлення"
BTN_SEND_CONTACT = "📱 Надіслати мій номер"
BTN_NO_COMMENT = "➡️ Без коментаря"
MENU_BUTTONS = {BTN_CATALOG, BTN_CART, BTN_ORDERS, BTN_SUPPORT, BTN_CONTACTS}


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_CATALOG)],
            [KeyboardButton(text=BTN_CART), KeyboardButton(text=BTN_ORDERS)],
            [KeyboardButton(text=BTN_SUPPORT), KeyboardButton(text=BTN_CONTACTS)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Оберіть розділ меню",
    )


def checkout_reply(*options: str, request_contact: bool = False) -> ReplyKeyboardMarkup:
    rows: list[list[KeyboardButton]] = []
    if request_contact:
        rows.append([KeyboardButton(text=BTN_SEND_CONTACT, request_contact=True)])
    rows += [[KeyboardButton(text=o)] for o in options if o]
    rows.append([KeyboardButton(text=BTN_CANCEL_CHECKOUT)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=False)


def _kb(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _btn(text: str, cb) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=cb.pack())


# ---- Catalog ---------------------------------------------------------------------


def categories_kb(items: list[tuple[Category, int]], back_to: int | None) -> InlineKeyboardMarkup:
    rows = [[_btn(f"{c.name} ({n})" if n else c.name, CatCb(id=c.id))] for c, n in items]
    if back_to is not None:
        rows.append([_btn("⬅️ Назад", CatCb(id=back_to))])
    return _kb(rows)


def category_kb(
    subcats: list[tuple[Category, int]], products: list[Product], category: Category, page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [[_btn(f"📂 {c.name}", CatCb(id=c.id))] for c, _ in subcats]
    for p in products:
        mark = "" if p.is_orderable else "⏳ "
        rows.append([_btn(truncate(f"{mark}{p.name} — {money(p.price)}", 60), ProdCb(action="open", id=p.id))])
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(_btn("◀️", CatCb(id=category.id, page=page - 1)))
        nav.append(_btn(f"{page + 1}/{pages}", CatCb(id=category.id, page=page)))
        if page < pages - 1:
            nav.append(_btn("▶️", CatCb(id=category.id, page=page + 1)))
        rows.append(nav)
    rows.append([_btn("⬅️ До категорій", CatCb(id=category.parent_id or 0))])
    return _kb(rows)


def product_kb(product: Product, photo_index: int) -> InlineKeyboardMarkup:
    rows = []
    if product.is_orderable:
        rows.append([_btn("🛒 Додати в кошик", ProdCb(action="add", id=product.id))])
    n = len(product.images or [])
    if n > 1:
        rows.append(
            [
                _btn("◀️", ProdCb(action="photo", id=product.id, i=(photo_index - 1) % n)),
                _btn(f"🖼 {photo_index + 1}/{n}", ProdCb(action="photo", id=product.id, i=photo_index)),
                _btn("▶️", ProdCb(action="photo", id=product.id, i=(photo_index + 1) % n)),
            ]
        )
    rows.append([_btn("📄 Опис і характеристики", ProdCb(action="info", id=product.id))])
    ask = "❓ Запитати про наявність" if not product.is_orderable else "❓ Задати питання"
    rows.append([_btn(ask, SupportCb(action="ask", product=product.id))])
    rows.append(
        [_btn("⬅️ Назад до каталогу", CatCb(id=product.category_id or 0)), _btn("🛒 Кошик", CartCb(action="show"))]
    )
    return _kb(rows)


def product_info_kb(product: Product) -> InlineKeyboardMarkup:
    rows = []
    if product.is_orderable:
        rows.append([_btn("🛒 Додати в кошик", ProdCb(action="add", id=product.id))])
    if product.permalink:
        rows.append([InlineKeyboardButton(text="🌐 Відкрити на сайті", url=product.permalink)])
    rows.append([_btn("⬅️ До товару", ProdCb(action="open", id=product.id))])
    return _kb(rows)


def catalog_unavailable_kb(website_url: str) -> InlineKeyboardMarkup:
    return _kb([[InlineKeyboardButton(text="🌐 Відкрити сайт", url=website_url)]])


# ---- Cart ------------------------------------------------------------------------


def cart_kb(lines: list[CartLine]) -> InlineKeyboardMarkup:
    rows = []
    for n, line in enumerate(lines, 1):
        rows.append([_btn(truncate(f"{n}. {line.name}", 60), ProdCb(action="open", id=line.product_id))])
        rows.append(
            [
                _btn("➖", CartCb(action="dec", id=line.item_id)),
                _btn(f"{line.quantity} шт.", CartCb(action="show")),
                _btn("➕", CartCb(action="inc", id=line.item_id)),
                _btn("🗑", CartCb(action="del", id=line.item_id)),
            ]
        )
    if lines:
        rows.append([_btn("✅ Оформити замовлення", CartCb(action="checkout"))])
        rows.append([_btn("🧹 Очистити кошик", CartCb(action="clear"))])
    rows.append([_btn("🛍 До каталогу", CatCb(id=0))])
    return _kb(rows)


def confirm_clear_kb() -> InlineKeyboardMarkup:
    return _kb([[_btn("✅ Так, очистити", CartCb(action="clear_yes")), _btn("↩️ Ні", CartCb(action="show"))]])


# ---- Checkout --------------------------------------------------------------------


def cart_changed_kb() -> InlineKeyboardMarkup:
    return _kb(
        [
            [_btn("✅ Продовжити за новими цінами", CheckoutCb(action="start"))],
            [_btn("🛒 Повернутися в кошик", CartCb(action="show"))],
        ]
    )


def delivery_kb(pickup_enabled: bool) -> InlineKeyboardMarkup:
    icons = {"np_branch": "🏤", "np_locker": "📮", "np_courier": "🚚", "pickup": "🏭"}
    rows = [
        [_btn(f"{icons[k]} {label}", CheckoutCb(action="delivery", value=k))]
        for k, label in DELIVERY_METHODS.items()
        if k != "pickup" or pickup_enabled
    ]
    return _kb(rows)


def summary_kb() -> InlineKeyboardMarkup:
    return _kb(
        [
            [_btn("✅ Підтвердити замовлення", CheckoutCb(action="confirm"))],
            [_btn("❌ Скасувати", CheckoutCb(action="cancel"))],
        ]
    )


# ---- Client orders ---------------------------------------------------------------


def my_orders_kb(orders: list[Order], page: int, pages: int, tz: str) -> InlineKeyboardMarkup:
    rows = [
        [_btn(f"№{o.order_number} · {fmt_dt(o.created_at, tz)[:10]} · {status_label(o.status)}", MyOrderCb(action="open", id=o.id))]
        for o in orders
    ]
    nav = []
    if page > 0:
        nav.append(_btn("◀️", MyOrderCb(action="list", page=page - 1)))
    if page < pages - 1:
        nav.append(_btn("▶️", MyOrderCb(action="list", page=page + 1)))
    if nav:
        rows.append(nav)
    return _kb(rows)


def my_order_kb(order: Order) -> InlineKeyboardMarkup:
    return _kb(
        [
            [_btn("💬 Запитати про замовлення", SupportCb(action="ask", order=order.id))],
            [_btn("⬅️ До моїх замовлень", MyOrderCb(action="list"))],
        ]
    )


# ---- Support ---------------------------------------------------------------------


def support_cancel_kb() -> InlineKeyboardMarkup:
    return _kb([[_btn("❌ Скасувати", SupportCb(action="cancel"))]])


def free_text_kb() -> InlineKeyboardMarkup:
    return _kb(
        [[_btn("✅ Так, надіслати", SupportCb(action="send_free")), _btn("❌ Ні", SupportCb(action="cancel"))]]
    )


def client_reply_kb(order_id: int | None) -> InlineKeyboardMarkup:
    return _kb([[_btn("↩️ Відповісти", SupportCb(action="ask", order=order_id or 0))]])


def contacts_kb(website_url: str) -> InlineKeyboardMarkup:
    return _kb(
        [
            [InlineKeyboardButton(text="🌐 Сайт dia-n.com", url=website_url)],
            [_btn("💬 Написати нам", SupportCb(action="ask"))],
        ]
    )


# ---- Admin -----------------------------------------------------------------------

ADMIN_STATUS_BUTTONS = {
    OrderStatus.CONFIRMED: "✅ Підтвердити",
    OrderStatus.PROCESSING: "📦 В обробку",
    OrderStatus.SHIPPED: "🚚 Відправлено",
    OrderStatus.COMPLETED: "🎉 Виконано",
    OrderStatus.CANCELLED: "❌ Скасувати",
}


def admin_menu_kb(new_count: int) -> InlineKeyboardMarkup:
    return _kb(
        [
            [_btn(f"📥 Нові замовлення ({new_count})", AdminCb(action="list", value=OrderStatus.NEW))],
            [_btn("📦 Усі замовлення", AdminCb(action="list"))],
            [_btn("👥 Клієнти", AdminCb(action="clients")), _btn("💬 Повідомлення", AdminCb(action="msgs"))],
            [_btn("📊 Коротка статистика", AdminCb(action="stats"))],
            [_btn("🔄 Синхронізація товарів", AdminCb(action="sync"))],
            [_btn("⚙️ Налаштування", AdminCb(action="settings"))],
        ]
    )


def admin_back_kb() -> InlineKeyboardMarkup:
    return _kb([[_btn("⬅️ Меню адміністратора", AdminCb(action="menu"))]])


def admin_input_cancel_kb() -> InlineKeyboardMarkup:
    return _kb([[_btn("❌ Скасувати", AdminCb(action="cancel_input"))]])


def admin_orders_kb(orders: list[Order], status: str, page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [
            _btn(
                truncate(f"№{o.order_number} · {money(o.total_amount)} · {o.customer_name} · {status_label(o.status)[:2]}", 60),
                AdminCb(action="order", id=o.id),
            )
        ]
        for o in orders
    ]
    nav = []
    if page > 0:
        nav.append(_btn("◀️", AdminCb(action="list", page=page - 1, value=status)))
    if page < pages - 1:
        nav.append(_btn("▶️", AdminCb(action="list", page=page + 1, value=status)))
    if nav:
        rows.append(nav)
    rows.append([_btn("🔎 Пошук за номером або телефоном", AdminCb(action="search"))])
    rows.append([_btn("⬅️ Меню адміністратора", AdminCb(action="menu"))])
    return _kb(rows)


def admin_order_kb(order: Order) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for status in ALLOWED_TRANSITIONS.get(order.status, ()):
        builder.button(text=ADMIN_STATUS_BUTTONS[status], callback_data=AdminCb(action="st", id=order.id, value=status))
    builder.adjust(2)
    builder.row(_btn("💬 Написати клієнту", AdminCb(action="reply", id=order.user_id, value=str(order.id))))
    builder.row(_btn("📝 Внутрішній коментар", AdminCb(action="note", id=order.id)))
    builder.row(_btn("⬅️ Меню адміністратора", AdminCb(action="menu")))
    return builder.as_markup()


def admin_confirm_status_kb(order: Order, status: str) -> InlineKeyboardMarkup:
    return _kb(
        [
            [
                _btn(f"Так, {ADMIN_STATUS_BUTTONS[status].split(' ', 1)[1].lower()}", AdminCb(action="st_yes", id=order.id, value=status)),
                _btn("↩️ Ні", AdminCb(action="order", id=order.id)),
            ]
        ]
    )


def admin_clients_kb(rows_data: list[tuple[int, str]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [[_btn(truncate(label, 60), AdminCb(action="client", id=uid))] for uid, label in rows_data]
    nav = []
    if page > 0:
        nav.append(_btn("◀️", AdminCb(action="clients", page=page - 1)))
    if page < pages - 1:
        nav.append(_btn("▶️", AdminCb(action="clients", page=page + 1)))
    if nav:
        rows.append(nav)
    rows.append([_btn("⬅️ Меню адміністратора", AdminCb(action="menu"))])
    return _kb(rows)


def admin_client_kb(user_id: int, orders: list[Order]) -> InlineKeyboardMarkup:
    rows = [
        [_btn(f"№{o.order_number} · {money(o.total_amount)} · {status_label(o.status)}", AdminCb(action="order", id=o.id))]
        for o in orders
    ]
    rows.append([_btn("💬 Написати клієнту", AdminCb(action="reply", id=user_id))])
    rows.append([_btn("⬅️ Клієнти", AdminCb(action="clients"))])
    return _kb(rows)


def admin_threads_kb(rows_data: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    rows = [[_btn(truncate(label, 60), AdminCb(action="thread", id=uid))] for uid, label in rows_data]
    rows.append([_btn("⬅️ Меню адміністратора", AdminCb(action="menu"))])
    return _kb(rows)


def admin_thread_kb(user_id: int, order_id: int | None) -> InlineKeyboardMarkup:
    return _kb(
        [
            [_btn("↩️ Відповісти", AdminCb(action="reply", id=user_id, value=str(order_id or "")))],
            [_btn("👤 Картка клієнта", AdminCb(action="client", id=user_id))],
            [_btn("⬅️ Повідомлення", AdminCb(action="msgs"))],
        ]
    )


def admin_incoming_kb(user_id: int, order_id: int | None) -> InlineKeyboardMarkup:
    """Under a forwarded client message."""
    return _kb([[_btn("↩️ Відповісти", AdminCb(action="reply", id=user_id, value=str(order_id or "")))]])


def home_kb() -> InlineKeyboardMarkup:
    return _kb([[_btn("🏠 Головне меню", MenuCb(action="home"))]])
