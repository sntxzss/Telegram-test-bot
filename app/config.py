"""Application configuration loaded from environment variables / .env file."""

from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Telegram
    bot_token: SecretStr
    # 0 = admin panel disabled until set. Send /myid to the bot to find your ID.
    owner_telegram_id: int = 0

    # Storage
    database_url: str = "sqlite+aiosqlite:///./data/bot.db"

    # Website integration (WooCommerce Store API, public, no keys required)
    website_url: str = "https://dia-n.com"
    sync_interval_minutes: int = Field(default=30, ge=5)
    http_timeout_seconds: float = Field(default=20, gt=0)

    # Business
    timezone: str = "Europe/Kyiv"
    order_number_offset: int = 1000
    company_name: str = "ДІА-Н"
    # Defaults are the public contacts from https://dia-n.com/contacts/
    contact_phones: str = "+38 (097) 343-83-57, +38 (066) 942-46-53"  # comma separated
    contact_email: str = "sales@dia-n.com"
    contact_address: str = "м. Львів, вул. Замарстинівська, 41"
    work_hours: str = "Пн-Пт: 09:00-18:00, Сб: 09:00-15:00"
    pickup_address: str = "м. Львів, вул. Замарстинівська, 41"  # empty = pickup option hidden

    log_level: str = "INFO"

    # Webhook mode (Render, Koyeb...). Empty = long polling.
    # On Render RENDER_EXTERNAL_URL is set automatically, so nothing to configure.
    webhook_base_url: str = Field(default="", validation_alias=AliasChoices("WEBHOOK_BASE_URL", "RENDER_EXTERNAL_URL"))
    port: int = 8080  # Render sets PORT automatically

    @property
    def phones(self) -> list[str]:
        return [p.strip() for p in self.contact_phones.split(",") if p.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
