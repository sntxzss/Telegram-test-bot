from aiogram.filters.callback_data import CallbackData


class MenuCb(CallbackData, prefix="menu"):
    action: str  # home


class CatCb(CallbackData, prefix="c"):
    id: int = 0  # 0 = root
    page: int = 0


class ProdCb(CallbackData, prefix="p"):
    action: str  # open, photo, info, add
    id: int
    i: int = 0  # photo index


class CartCb(CallbackData, prefix="k"):
    action: str  # show, inc, dec, del, clear, clear_yes, checkout
    id: int = 0


class CheckoutCb(CallbackData, prefix="o"):
    action: str  # start, delivery, confirm, cancel
    value: str = ""


class MyOrderCb(CallbackData, prefix="m"):
    action: str  # list, open
    id: int = 0
    page: int = 0


class SupportCb(CallbackData, prefix="s"):
    action: str  # ask, send_free, cancel
    order: int = 0
    product: int = 0


class AdminCb(CallbackData, prefix="a"):
    action: str
    id: int = 0
    page: int = 0
    value: str = ""
