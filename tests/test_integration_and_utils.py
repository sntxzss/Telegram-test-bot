"""Website integration with mocked HTTP responses (same shape as the real Store API).
No requests reach dia-n.com."""

import httpx
import pytest

from app.database.session import normalize_database_url
from app.integrations.base import CatalogSourceError
from app.integrations.dia_n_website import DiaNWebsiteSource
from app.utils.formatting import money
from app.utils.html_text import parse_description
from app.utils.validation import normalize_phone, validate_full_name

PRICES = {
    "price": "417000", "regular_price": "417000", "sale_price": "417000", "currency_code": "UAH",
    "currency_minor_unit": 2,
}
DESCRIPTION = (
    "<p><strong>Стабілізатор</strong> для котла.</p><h2>Особливості</h2><ul><li>Безшумний.</li></ul>"
    "<h2>Технічні характеристики</h2><table><tbody>"
    "<tr><td class=\"col1\">Номінальна потужність</td><td>600 Вт</td></tr>"
    "<tr><td>Вага (не більше)</td><td><span>3 кг</span></td></tr></tbody></table>"
)


def product_json(pid: int, **over) -> dict:
    data = {
        "id": pid, "name": "Трансформатор розв&#8217;язки", "slug": f"p{pid}", "type": "simple",
        "permalink": f"https://dia-n.com/shop/p{pid}/", "sku": f"sku-{pid}",
        "short_description": "<p>Короткий <b>опис</b></p>", "description": DESCRIPTION, "prices": PRICES,
        "images": [{"src": "https://dia-n.com/a.webp"}, {"src": "https://dia-n.com/b.webp"}],
        "categories": [{"id": 20}], "attributes": [], "is_in_stock": False, "is_purchasable": True,
        "stock_availability": {"text": "Немає в наявності", "class": "out-of-stock"},
    }
    data.update(over)
    return data


def make_source(handler) -> DiaNWebsiteSource:
    return DiaNWebsiteSource("https://dia-n.test", retries=1, transport=httpx.MockTransport(handler))


async def test_fetch_products_parses_store_api_and_paginates():
    seen_pages = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/wp-json/wc/store/v1/products"
        page = int(request.url.params["page"])
        seen_pages.append(page)
        return httpx.Response(200, json=[product_json(page)], headers={"X-WP-TotalPages": "2"})

    source = make_source(handler)
    products = await source.fetch_products()
    await source.aclose()
    assert seen_pages == [1, 2] and len(products) == 2
    p = products[0]
    assert p.name == "Трансформатор розв’язки"  # HTML entities decoded
    assert p.price == 417000 and p.stock_status == "outofstock" and p.is_purchasable
    assert p.images == ["https://dia-n.com/a.webp", "https://dia-n.com/b.webp"]
    assert ("Номінальна потужність", "600 Вт") in p.specs and ("Вага (не більше)", "3 кг") in p.specs
    assert "• Безшумний." in p.description and "600 Вт" not in p.description
    assert p.short_description == "Короткий опис"


async def test_fetch_by_ids_uses_include_and_handles_empty_price():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["include"] == "1,2"
        return httpx.Response(200, json=[product_json(1, prices={**PRICES, "price": ""}, type="variable")])

    source = make_source(handler)
    [p] = await source.fetch_products_by_ids([2, 1])
    assert p.price is None and p.is_purchasable is False  # variable products are ordered via the manager


async def test_categories():
    def handler(request):
        return httpx.Response(200, json=[{"id": 20, "name": "Стабілізатори", "slug": "s", "parent": 0},
                                         {"id": 21, "name": "Під &amp; категорія", "slug": "c", "parent": 20}])

    cats = await make_source(handler).fetch_categories()
    assert cats[0].parent_external_id is None and cats[1].parent_external_id == 20
    assert cats[1].name == "Під & категорія"


@pytest.mark.parametrize(
    "response",
    [httpx.Response(500), httpx.Response(404), httpx.Response(200, text="<html>not json</html>"), httpx.Response(200, json={"code": "x"})],
)
async def test_errors_raise_catalog_source_error(response, monkeypatch):
    monkeypatch.setattr("app.integrations.dia_n_website.asyncio.sleep", _no_sleep)
    source = make_source(lambda request: response)
    with pytest.raises(CatalogSourceError):
        await source.fetch_products()


async def test_network_error_raises_catalog_source_error(monkeypatch):
    monkeypatch.setattr("app.integrations.dia_n_website.asyncio.sleep", _no_sleep)

    def handler(request):
        raise httpx.ConnectError("down")

    with pytest.raises(CatalogSourceError):
        await make_source(handler).fetch_categories()


async def _no_sleep(_):
    return None


def test_parse_description_without_table():
    text, specs = parse_description("<p>Один</p><p>Два &amp; три</p>")
    assert text == "Один\n\nДва & три" and specs == []


def test_money():
    assert money(417000) == "4 170 грн"
    assert money(123456789) == "1 234 567,89 грн"
    assert money(None) == "ціну уточнюйте"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0671234567", "+380671234567"), ("+38 (067) 123-45-67", "+380671234567"), ("380671234567", "+380671234567"),
     ("+48 123 456 789", "+48123456789"), ("12345", None), ("abc", None), ("067123456", None)],
)
def test_normalize_phone(raw, expected):
    assert normalize_phone(raw) == expected


def test_validate_full_name():
    assert validate_full_name("іван петренко") == "Іван Петренко"
    assert validate_full_name("Ольга Кос-Анатольська") == "Ольга Кос-Анатольська"
    assert validate_full_name("Іван") is None
    assert validate_full_name("Іван 123") is None


def test_replit_postgres_url_is_adapted():
    url, args = normalize_database_url("postgresql://u:p@host.neon.tech/db?sslmode=require")
    assert url.drivername == "postgresql+asyncpg" and "sslmode" not in url.query and args == {"ssl": "require"}
    url, args = normalize_database_url("sqlite+aiosqlite:///./data/bot.db")
    assert url.drivername == "sqlite+aiosqlite" and args == {}


def test_migrations_match_models(tmp_path):
    """alembic upgrade head produces exactly the schema described by the models."""
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.database.models import Base
    from app.main import ROOT
    from alembic.config import Config

    db = tmp_path / "m.db"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = f"sqlite+aiosqlite:///{db.as_posix()}"
    command.upgrade(cfg, "head")
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == []
