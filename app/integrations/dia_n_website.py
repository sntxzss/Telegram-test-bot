"""dia-n.com integration via the public WooCommerce Store API (/wp-json/wc/store/v1).

The Store API is read-only for catalog data and needs no API keys. We never
create carts or orders on the website: orders live only in the bot database.
"""

import asyncio
import logging
from typing import Any

import httpx

from app.database.models import StockStatus
from app.integrations.base import CatalogSourceError, ExternalCategory, ExternalProduct
from app.utils.html_text import html_to_text, parse_description, unescape

logger = logging.getLogger(__name__)

API_PATH = "/wp-json/wc/store/v1"
PER_PAGE = 100
MAX_PAGES = 50
_STOCK_MAP = {
    "in-stock": StockStatus.IN_STOCK,
    "out-of-stock": StockStatus.OUT_OF_STOCK,
    "available-on-backorder": StockStatus.ON_BACKORDER,
    "on-backorder": StockStatus.ON_BACKORDER,
}


class DiaNWebsiteSource:
    def __init__(
        self,
        base_url: str,
        timeout: float = 20,
        retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._retries = retries
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + API_PATH,
            timeout=timeout,
            headers={"User-Agent": "DIA-N-TelegramBot/1.0", "Accept": "application/json"},
            follow_redirects=True,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    # ---- HTTP -----------------------------------------------------------------

    async def _get(self, path: str, params: dict[str, Any]) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                response = await self._client.get(path, params=params)
                if response.status_code >= 500 or response.status_code == 429:
                    raise httpx.HTTPStatusError(
                        f"HTTP {response.status_code}", request=response.request, response=response
                    )
                response.raise_for_status()
                return response
            except httpx.HTTPStatusError as exc:
                last_error = exc
                if exc.response.status_code < 500 and exc.response.status_code != 429:
                    break  # client errors will not fix themselves
            except httpx.HTTPError as exc:
                last_error = exc
            if attempt < self._retries:
                await asyncio.sleep(1.5 * (attempt + 1))
        raise CatalogSourceError(f"Сайт недоступний ({path}): {last_error}") from last_error

    async def _get_all(self, path: str, params: dict[str, Any] | None = None) -> list[dict]:
        items: list[dict] = []
        page = 1
        while page <= MAX_PAGES:
            response = await self._get(path, {**(params or {}), "per_page": PER_PAGE, "page": page})
            try:
                batch = response.json()
            except ValueError as exc:
                raise CatalogSourceError(f"Некоректна відповідь сайту ({path})") from exc
            if not isinstance(batch, list):
                raise CatalogSourceError(f"Неочікуваний формат відповіді сайту ({path})")
            items.extend(batch)
            total_pages = int(response.headers.get("X-WP-TotalPages", "1") or 1)
            if page >= total_pages or not batch:
                break
            page += 1
        return items

    # ---- Public API -----------------------------------------------------------

    async def fetch_categories(self) -> list[ExternalCategory]:
        raw = await self._get_all("/products/categories")
        try:
            return [
                ExternalCategory(
                    external_id=int(c["id"]),
                    name=unescape(c["name"]),
                    slug=c.get("slug", ""),
                    parent_external_id=int(c.get("parent") or 0) or None,
                )
                for c in raw
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise CatalogSourceError("Некоректні дані категорій") from exc

    async def fetch_products(self) -> list[ExternalProduct]:
        raw = await self._get_all("/products", {"orderby": "title", "order": "asc"})
        return [self._parse_product(p) for p in raw]

    async def fetch_products_by_ids(self, external_ids: list[int]) -> list[ExternalProduct]:
        if not external_ids:
            return []
        raw = await self._get_all("/products", {"include": ",".join(map(str, sorted(set(external_ids))))})
        return [self._parse_product(p) for p in raw]

    # ---- Parsing --------------------------------------------------------------

    @staticmethod
    def _parse_price(prices: dict) -> int | None:
        value = prices.get("price")
        if value in (None, ""):
            return None
        minor_unit = int(prices.get("currency_minor_unit", 2))
        amount = int(value)
        # normalize to kopecks (2 decimal places)
        return amount * 10 ** (2 - minor_unit) if minor_unit <= 2 else amount // 10 ** (minor_unit - 2)

    @classmethod
    def _parse_product(cls, p: dict) -> ExternalProduct:
        try:
            description, specs = parse_description(p.get("description", ""))
            # Store API attributes (if the shop ever fills them) are added to specs
            for attr in p.get("attributes") or []:
                terms = ", ".join(unescape(t.get("name", "")) for t in attr.get("terms", []))
                if attr.get("name") and terms:
                    specs.append((unescape(attr["name"]), terms))
            availability = (p.get("stock_availability") or {}).get("class", "")
            stock = _STOCK_MAP.get(availability) or (
                StockStatus.IN_STOCK if p.get("is_in_stock") else StockStatus.OUT_OF_STOCK
            )
            return ExternalProduct(
                external_id=int(p["id"]),
                name=unescape(p["name"]),
                slug=p.get("slug", ""),
                permalink=p.get("permalink", ""),
                short_description=html_to_text(p.get("short_description", "")),
                description=description,
                specs=specs,
                price=cls._parse_price(p.get("prices") or {}),
                images=[img["src"] for img in p.get("images") or [] if img.get("src")],
                sku=unescape(p.get("sku") or ""),
                stock_status=str(stock),
                # variable/grouped products need option selection: order them via the manager
                is_purchasable=bool(p.get("is_purchasable")) and p.get("type", "simple") == "simple",
                category_external_ids=[int(c["id"]) for c in p.get("categories") or []],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CatalogSourceError(f"Некоректні дані товару {p.get('id')!r}") from exc
