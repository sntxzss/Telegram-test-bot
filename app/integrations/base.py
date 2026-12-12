"""Integration interface between the bot and a product data source.

Business logic depends only on these types, so the data source (Store API,
authenticated REST API, CSV feed...) can be replaced without touching the bot.
"""

from dataclasses import dataclass, field
from typing import Protocol


class CatalogSourceError(Exception):
    """The data source is unreachable or returned unusable data."""


@dataclass(frozen=True)
class ExternalCategory:
    external_id: int
    name: str
    slug: str
    parent_external_id: int | None


@dataclass(frozen=True)
class ExternalProduct:
    external_id: int
    name: str
    slug: str
    permalink: str
    short_description: str  # plain text
    description: str  # plain text without the specs table
    specs: list[tuple[str, str]]
    price: int | None  # kopecks
    images: list[str]
    sku: str
    stock_status: str  # StockStatus value
    is_purchasable: bool
    category_external_ids: list[int] = field(default_factory=list)


class CatalogSource(Protocol):
    async def fetch_categories(self) -> list[ExternalCategory]: ...

    async def fetch_products(self) -> list[ExternalProduct]: ...

    async def fetch_products_by_ids(self, external_ids: list[int]) -> list[ExternalProduct]:
        """Fresh data for specific products. Products missing from the result no longer exist."""
        ...

    async def aclose(self) -> None: ...
