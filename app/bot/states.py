from aiogram.fsm.state import State, StatesGroup


class Checkout(StatesGroup):
    name = State()
    phone = State()
    delivery = State()
    city = State()
    details = State()
    comment = State()
    confirm = State()


class Support(StatesGroup):
    message = State()
    confirm_free_text = State()


class AdminInput(StatesGroup):
    reply = State()
    note = State()
    search = State()
