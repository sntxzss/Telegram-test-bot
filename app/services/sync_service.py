"""Catalog synchronization: website -> local database (which acts as the catalog cache).

If a sync fails, the previously synced catalog is kept untouched and the
owner is notified once (and again when the sync recovers).
"""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import utcnow
from app.database.repositories import catalog as catalog_repo
from app.integrations.base import CatalogSource, CatalogSourceError
from app.services.notification_service import NotificationService
from app.utils.formatting import e

logger = logging.getLogger(__name__)


@dataclass
class SyncResult:
    ok: bool
    categories: int = 0
    products: int = 0
    stats: dict[str, int] = field(default_factory=dict)
    error: str = ""


class SyncService:
    def __init__(
        self,
        source: CatalogSource,
        sessionmaker: async_sessionmaker[AsyncSession],
        notifier: NotificationService | None,
        interval_minutes: int,
    ) -> None:
        self._source = source
        self._sessionmaker = sessionmaker
        self._notifier = notifier
        self._interval = interval_minutes * 60
        self._lock = asyncio.Lock()
        self._failure_notified = False
        self.last_success_at: datetime | None = None
        self.last_error: str = ""
        self.last_result: SyncResult | None = None

    async def sync(self, notify: bool = True) -> SyncResult:
        async with self._lock:
            try:
                categories = await self._source.fetch_categories()
                products = await self._source.fetch_products()
                async with self._sessionmaker() as session:
                    if not products and await catalog_repo.count_active_products(session) > 0:
                        raise CatalogSourceError("Сайт повернув порожній каталог — попередні дані збережено")
                    await catalog_repo.apply_categories(session, categories)
                    stats = await catalog_repo.apply_products(session, products, full=True)
                    await session.commit()
            except (CatalogSourceError, SQLAlchemyError) as exc:
                logger.warning("Catalog sync failed: %s", exc)
                self.last_error = str(exc)
                result = SyncResult(ok=False, error=str(exc))
                self.last_result = result
                if notify and not self._failure_notified and self._notifier:
                    self._failure_notified = True
                    await self._notifier.notify_owner(
                        "⚠️ <b>Не вдалося синхронізувати товари із сайтом</b>\n"
                        f"{e(exc)}\n\nБот продовжує працювати з останніми збереженими даними."
                    )
                return result

            self.last_success_at = utcnow()
            self.last_error = ""
            result = SyncResult(ok=True, categories=len(categories), products=len(products), stats=stats)
            self.last_result = result
            logger.info("Catalog synced: %s categories, %s products, %s", len(categories), len(products), stats)
            if self._failure_notified:
                self._failure_notified = False
                if notify and self._notifier:
                    await self._notifier.notify_owner("✅ Синхронізацію товарів із сайтом відновлено.")
            return result

    async def refresh_products(self, session: AsyncSession, external_ids: list[int]) -> bool:
        """Fetch fresh price/stock for specific products (used before checkout). False if the site is down."""
        if not external_ids:
            return True
        try:
            products = await self._source.fetch_products_by_ids(external_ids)
        except CatalogSourceError as exc:
            logger.warning("Live price check failed, using cached data: %s", exc)
            return False
        await catalog_repo.apply_products(session, products, deactivate_missing_ids=set(external_ids))
        await session.commit()
        return True

    async def run_forever(self) -> None:
        while True:
            try:
                await self.sync()
            except Exception:  # never let the background loop die
                logger.exception("Unexpected error in catalog sync loop")
            await asyncio.sleep(self._interval)
