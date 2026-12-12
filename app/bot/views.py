"""Message texts (Ukrainian, Telegram HTML)."""

from datetime import timedelta

from app.config import Settings
from app.database.models import Order, Product, User, utcnow
from app.services.cart_service import CartCheck, CartLine
from app.services.order_service import CheckoutForm
from app.utils.formatting import (
    DELIVERY_METHODS,
    e,
    fmt_dt,
    local_dt,
    money,
    status_label,
    stock_label,
    truncate,
)

CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096


def product_caption(product: Product, settings: Settings) -> str:
    lines = [f"<b>{e(product.name)}</b>", "", f"💰 <b>{money(product.price)}</b>", stock_label(product.stock_status)]
    if product.is_active and not product.is_purchasable:
        lines.append("ℹ️ Замовлення цього товару — через менеджера")
    if product.sku:
        lines.append(f"Артикул: <code>{e(product.sku)}</code>")
    synced = product.last_synced_at
    if synced and local_dt(synced, settings.timezone) < local_dt(utcnow(), settings.timezone) - timedelta(
        minutes=settings.sync_interval_minutes * 4
    ):
        lines.append("⚠️ Дані могли змінитися — ціну перевіримо під час оформлення.")
    head = "\n".join(lines)
    room = CAPTION_LIMIT - len(head) - 4
    if product.short_description and room > 50:
        head += "\n\n" + e(truncate(product.short_description, room - 20))
    return head


def product_info_text(product: Product) -> str:
    parts = [f"<b>{e(product.name)}</b>"]
    if product.description:
        parts.append(e(truncate(product.description, 2000)))
    if product.specs:
        spec_lines = [f"• {e(k)}: <b>{e(v)}</b>" for k, v in product.specs]
        parts.append("<b>Технічні характеристики</b>\n" + "\n".join(spec_lines))
    text = "\n\n".join(parts)
    if len(text) > TEXT_LIMIT - 100:
        text = text[: TEXT_LIMIT - 150].rsplit("\n", 1)[0] + "\n…\n\nПовний опис — на сайті 👇"
    return text


def cart_text(lines: list[CartLine]) -> str:
    if not lines:
        return "🛒 <b>Кошик порожній</b>\n\nОберіть товари в каталозі."
    rows = ["🛒 <b>Ваш кошик</b>", ""]
    total = 0
    for n, line in enumerate(lines, 1):
        if not line.orderable:
            rows.append(f"{n}. {e(line.name)}\n   ⚠️ <i>зараз недоступний — буде прибраний під час оформлення</i>")
            continue
        total += line.total
        rows.append(f"{n}. {e(line.name)}\n   {line.quantity} × {money(line.unit_price)} = <b>{money(line.total)}</b>")
    rows += ["", f"Разом: <b>{money(total)}</b>"]
    return "\n".join(rows)


def cart_changes_text(check: CartCheck) -> str:
    rows = ["⚠️ <b>Дані в кошику оновилися</b>", ""]
    for name, old, new in check.price_changes:
        if old is None:
            continue
        rows.append(f"• {e(name)}: <s>{money(old)}</s> → <b>{money(new)}</b>")
    for name in check.removed:
        rows.append(f"• {e(name)} — <i>більше недоступний, прибрано з кошика</i>")
    if check.lines:
        rows += ["", f"Нова сума: <b>{money(check.total)}</b>"]
    return "\n".join(rows)


def _items_block(items: list[tuple[str, int, int, int]]) -> str:
    return "\n".join(f"• {e(name)} — {qty} шт. × {money(price)} = {money(total)}" for name, qty, price, total in items)


def _delivery_block(method: str, city: str, details: str) -> str:
    rows = [f"Доставка: {e(DELIVERY_METHODS.get(method, method))}"]
    if city:
        rows.append(f"Місто: {e(city)}")
    if details:
        label = {"np_branch": "Відділення", "np_locker": "Поштомат", "np_courier": "Адреса", "pickup": "Адреса"}
        rows.append(f"{label.get(method, 'Деталі')}: {e(details)}")
    return "\n".join(rows)


def summary_text(form: CheckoutForm, check: CartCheck, notice: str = "") -> str:
    items = [(line.name, line.quantity, line.unit_price, line.total) for line in check.lines]
    parts = []
    if notice:
        parts.append(notice)
    parts += [
        "📋 <b>Перевірте замовлення</b>",
        "<b>Товари:</b>\n" + _items_block(items),
        f"<b>Сума: {money(check.total)}</b>",
        f"👤 {e(form.customer_name)}\n📞 {e(form.phone)}",
        _delivery_block(form.delivery_method, form.city, form.delivery_details),
    ]
    if form.comment:
        parts.append(f"💬 Коментар: {e(form.comment)}")
    parts.append("<i>Вартість доставки — за тарифами перевізника. Оплату та доставку менеджер узгодить з вами.</i>")
    return "\n\n".join(parts)


def order_received_text(order: Order) -> str:
    return (
        f"📨 <b>Заявку №{order.order_number} отримано!</b>\n\n"
        f"Сума: <b>{money(order.total_amount)}</b>\n\n"
        "Менеджер перевірить наявність і зв'яжеться з вами, щоб підтвердити замовлення, "
        "оплату та доставку.\n\nСтатус заявки можна переглянути в розділі «📦 Мої замовлення»."
    )


def client_order_text(order: Order, tz: str) -> str:
    items = [(i.product_name, i.quantity, i.unit_price, i.total_price) for i in order.items]
    parts = [
        f"📦 <b>Замовлення №{order.order_number}</b>\n{fmt_dt(order.created_at, tz)}",
        f"Статус: <b>{status_label(order.status)}</b>",
        "<b>Товари:</b>\n" + _items_block(items),
        f"<b>Сума: {money(order.total_amount)}</b>",
        _delivery_block(order.delivery_method, order.city, order.delivery_details),
    ]
    if order.comment:
        parts.append(f"💬 Коментар: {e(order.comment)}")
    return "\n\n".join(parts)


def admin_order_text(order: Order, tz: str, title: str = "") -> str:
    """Full order card for the owner (includes contacts and internal note)."""
    user: User = order.user
    tg = f'<a href="tg://user?id={user.telegram_id}">{e(user.full_name or "профіль")}</a>'
    if user.username:
        tg += f" (@{e(user.username)})"
    items = [(i.product_name, i.quantity, i.unit_price, i.total_price) for i in order.items]
    parts = [
        f"<b>{title or 'ЗАМОВЛЕННЯ'} №{order.order_number}</b>\n{fmt_dt(order.created_at, tz)} · {status_label(order.status)}",
        f"Клієнт: {e(order.customer_name)}\nТелефон: {e(order.phone)}\nTelegram: {tg}",
        "<b>Товари:</b>\n"
        + "\n".join(
            f"• {e(name)}{f' [{e(i.sku)}]' if i.sku else ''} — {qty} шт. — {money(total)}"
            for (name, qty, _price, total), i in zip(items, order.items, strict=True)
        ),
        f"<b>Сума: {money(order.total_amount)}</b>",
        _delivery_block(order.delivery_method, order.city, order.delivery_details),
    ]
    if order.comment:
        parts.append(f"Коментар: {e(order.comment)}")
    if not order.prices_verified:
        parts.append("⚠️ <i>Сайт був недоступний під час оформлення — ціни взято з останньої синхронізації.</i>")
    if order.internal_note:
        parts.append(f"📝 <b>Внутрішній коментар:</b>\n{e(order.internal_note)}")
    if len(order.history) > 1:
        hist = [
            f"{fmt_dt(h.changed_at, tz)} — {status_label(h.new_status)}" for h in order.history[-5:]
        ]
        parts.append("<b>Історія:</b>\n" + "\n".join(hist))
    return truncate("\n\n".join(parts), TEXT_LIMIT)


def contacts_text(settings: Settings) -> str:
    rows = [f"📞 <b>Контакти {e(settings.company_name)}</b>", ""]
    if settings.contact_address:
        rows.append(f"📍 {e(settings.contact_address)}")
    for phone in settings.phones:
        rows.append(f"☎️ {e(phone)}")
    if settings.contact_email:
        rows.append(f"✉️ {e(settings.contact_email)}")
    if settings.work_hours:
        rows.append(f"🕘 {e(settings.work_hours)}")
    rows += ["", "Або напишіть нам прямо тут — кнопка «💬 Консультація»."]
    return "\n".join(rows)
