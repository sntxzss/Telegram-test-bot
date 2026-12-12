from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Category, Product, utcnow
from app.integrations.base import ExternalCategory, ExternalProduct


async def list_categories(session: AsyncSession, parent_id: int | None) -> list[tuple[Category, int]]:
    """Active categories under parent_id with their active product count.
    Empty categories are hidden unless they have subcategories."""
    counts = (
        select(Product.category_id, func.count(Product.id).label("cnt"))
        .where(Product.is_active.is_(True))
        .group_by(Product.category_id)
        .subquery()
    )
    stmt = (
        select(Category, func.coalesce(counts.c.cnt, 0))
        .outerjoin(counts, counts.c.category_id == Category.id)
        .where(
            Category.is_active.is_(True),
            Category.parent_id.is_(None) if parent_id is None else Category.parent_id == parent_id,
        )
        .order_by(Category.name)
    )
    rows = (await session.execute(stmt)).all()
    parents_with_children = set(
        (await session.scalars(select(Category.parent_id).where(Category.is_active.is_(True)))).all()
    )
    return [(c, n) for c, n in rows if n > 0 or c.id in parents_with_children]


async def get_category(session: AsyncSession, category_id: int) -> Category | None:
    return await session.get(Category, category_id)


async def list_products(session: AsyncSession, category_id: int, limit: int, offset: int) -> tuple[list[Product], int]:
    where = (Product.category_id == category_id, Product.is_active.is_(True))
    total = await session.scalar(select(func.count(Product.id)).where(*where))
    products = (
        await session.scalars(select(Product).where(*where).order_by(Product.name).limit(limit).offset(offset))
    ).all()
    return list(products), total or 0


async def get_product(session: AsyncSession, product_id: int) -> Product | None:
    return await session.get(Product, product_id)


async def count_active_products(session: AsyncSession) -> int:
    return await session.scalar(select(func.count(Product.id)).where(Product.is_active.is_(True))) or 0


async def last_synced_at(session: AsyncSession) -> datetime | None:
    return await session.scalar(select(func.max(Product.last_synced_at)).where(Product.is_active.is_(True)))


async def apply_categories(session: AsyncSession, categories: list[ExternalCategory]) -> None:
    existing = {c.external_id: c for c in (await session.scalars(select(Category))).all()}
    seen = set()
    for ext in categories:
        seen.add(ext.external_id)
        cat = existing.get(ext.external_id)
        if cat is None:
            cat = Category(external_id=ext.external_id, name=ext.name, slug=ext.slug)
            session.add(cat)
            existing[ext.external_id] = cat
        cat.name, cat.slug, cat.is_active = ext.name, ext.slug, True
    await session.flush()
    for ext in categories:
        parent = existing.get(ext.parent_external_id) if ext.parent_external_id else None
        existing[ext.external_id].parent_id = parent.id if parent else None
    for ext_id, cat in existing.items():
        if ext_id not in seen:
            cat.is_active = False
    await session.flush()


async def apply_products(
    session: AsyncSession, products: list[ExternalProduct], *, deactivate_missing_ids: set[int] | None = None,
    full: bool = False,
) -> dict[str, int]:
    """Upsert products. With full=True every product not in `products` is deactivated;
    otherwise only ids listed in deactivate_missing_ids are."""
    now = utcnow()
    categories = {c.external_id: c.id for c in (await session.scalars(select(Category))).all()}
    existing = {p.external_id: p for p in (await session.scalars(select(Product))).all()}
    stats = {"added": 0, "updated": 0, "deactivated": 0}
    seen = set()
    for ext in products:
        seen.add(ext.external_id)
        values = {
            "name": ext.name,
            "slug": ext.slug,
            "permalink": ext.permalink,
            "short_description": ext.short_description,
            "description": ext.description,
            "specs": [list(s) for s in ext.specs],
            "price": ext.price,
            "image_url": ext.images[0] if ext.images else None,
            "images": ext.images,
            "sku": ext.sku,
            "stock_status": ext.stock_status,
            "is_purchasable": ext.is_purchasable,
            "is_active": True,
            "category_id": next((categories[c] for c in ext.category_external_ids if c in categories), None),
        }
        product = existing.get(ext.external_id)
        if product is None:
            session.add(Product(external_id=ext.external_id, updated_at=now, last_synced_at=now, **values))
            stats["added"] += 1
            continue
        changed = {k: v for k, v in values.items() if getattr(product, k) != v}
        if changed:
            for k, v in changed.items():
                setattr(product, k, v)
            product.updated_at = now
            stats["updated"] += 1
        product.last_synced_at = now
    to_deactivate = (set(existing) - seen) if full else ((deactivate_missing_ids or set()) - seen)
    if to_deactivate:
        result = await session.execute(
            update(Product)
            .where(Product.external_id.in_(to_deactivate), Product.is_active.is_(True))
            .values(is_active=False, updated_at=now)
        )
        stats["deactivated"] = result.rowcount or 0
    await session.flush()
    return stats
