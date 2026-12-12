from datetime import UTC, datetime
from html import escape
from zoneinfo import ZoneInfo

from app.database.models import OrderStatus, StockStatus

STATUS_LABELS = {
    OrderStatus.NEW: "🕓 Очікує підтвердження",
    OrderStatus.CONFIRMED: "✅ Підтверджено",
    OrderStatus.PROCESSING: "🛠 В обробці",
    OrderStatus.SHIPPED: "🚚 Відправлено",
    OrderStatus.COMPLETED: "🎉 Виконано",
    OrderStatus.CANCELLED: "❌ Скасовано",
}

STOCK_LABELS = {
    StockStatus.IN_STOCK: "✅ В наявності",
    StockStatus.ON_BACKORDER: "🕓 Під замовлення",
    StockStatus.OUT_OF_STOCK: "❌ Немає в наявності",
}

DELIVERY_METHODS = {
    "np_branch": "Нова пошта — відділення",
    "np_locker": "Нова пошта — поштомат",
    "np_courier": "Кур'єр Нової пошти",
    "pickup": "Самовивіз",
}


def money(kopecks: int | None) -> str:
    if kopecks is None:
        return "ціну уточнюйте"
    uah, kop = divmod(kopecks, 100)
    whole = f"{uah:,}".replace(",", " ")
    return f"{whole},{kop:02d} грн" if kop else f"{whole} грн"


def status_label(status: str) -> str:
    return STATUS_LABELS.get(OrderStatus(status), status)


def stock_label(stock_status: str) -> str:
    return STOCK_LABELS.get(StockStatus(stock_status), stock_status)


def local_dt(value: datetime, tz: str) -> datetime:
    if value.tzinfo is None:  # SQLite returns naive datetimes; we always store UTC
        value = value.replace(tzinfo=UTC)
    return value.astimezone(ZoneInfo(tz))


def fmt_dt(value: datetime, tz: str) -> str:
    return local_dt(value, tz).strftime("%d.%m.%Y %H:%M")


def truncate(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def e(text: object) -> str:
    """Escape for Telegram HTML parse mode."""
    return escape(str(text), quote=False)
