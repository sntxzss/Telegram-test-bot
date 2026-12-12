from aiogram import Dispatcher
from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.fsm.strategy import FSMStrategy
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers import admin, cart, catalog, checkout, errors, orders, start, support
from app.bot.middlewares import DbSessionMiddleware, ThrottleCallbacksMiddleware
from app.config import Settings
from app.services.notification_service import NotificationService
from app.services.sync_service import SyncService


def build_dispatcher(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    sync_service: SyncService,
    notifier: NotificationService,
    storage: BaseStorage,
) -> Dispatcher:
    dp = Dispatcher(
        storage=storage,
        fsm_strategy=FSMStrategy.USER_IN_CHAT,
        # one update per user at a time: protects checkout from double taps and races
        events_isolation=SimpleEventIsolation(),
        settings=settings,
        sync_service=sync_service,
        notifier=notifier,
    )
    dp.update.outer_middleware(DbSessionMiddleware(sessionmaker))
    dp.callback_query.outer_middleware(ThrottleCallbacksMiddleware())
    # Order matters: admin (owner only) -> menu/commands -> features -> catch-all support
    routers = [
        errors.router,
        admin.router,
        start.router,
        catalog.router,
        cart.router,
        orders.router,
        checkout.router,
        support.router,
    ]
    for router in routers:  # allow building the dispatcher more than once (tests, restarts)
        if router.parent_router is not None:
            router.parent_router.sub_routers.remove(router)
            router._parent_router = None
    dp.include_routers(*routers)
    return dp
