"""Runtime configuration loaded from environment variables (and `.env` locally)."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Every store is one more pass over IKEA's product pages (6 requests on 2026-12-20) and one
# more row per product. 62 US stores answered that day; the stock stage's time budget
# (sources/ikea.py) fits about this many.
MAX_IKEA_STORES = 80
StoreCode = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,5}$")]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    pricepulse_env: Literal["local", "test", "dev", "prod"] = "local"
    user_agent: str = "pricepulse/0.1"
    aws_region: str = Field(default="us-east-1", validation_alias="AWS_REGION")

    # Database: a full SQLAlchemy URL (local), or the name of an SSM SecureString parameter
    # holding one (AWS). Read once per cold start.
    database_url: str | None = None
    database_url_ssm: str | None = None
    db_connect_wait_s: int = 45

    # Raw payload storage: local directory or S3 bucket.
    raw_local_dir: str | None = None
    raw_bucket: str | None = None

    # Ingestion. `run_lease_s` must equal the process Lambda's timeout: a `running` claim older
    # than that belongs to a worker Lambda has already killed, so a retry may take it over.
    # `min_products` (JSON, source code -> floor) is the count below which a payload is a broken
    # response, not a catalog; the same floors drive the low-products alarm.
    run_lease_s: int = 600
    min_products: dict[str, int] = Field(default_factory=dict)

    # IKEA stock (both unset: none is fetched). `ikea_zip`: the ZIP code whose home-delivery
    # status is recorded. `ikea_stores`: the store codes whose stock is, comma-separated.
    ikea_zip: str | None = Field(default=None, pattern=r"^[0-9]{5}$")
    ikea_stores: Annotated[list[StoreCode], NoDecode] = Field(
        default_factory=list, max_length=MAX_IKEA_STORES
    )

    # Alerts.
    alert_recipients: Annotated[list[str], NoDecode] = Field(default_factory=list)
    alert_min_discount_pct: Decimal = Decimal("20")
    retention_months: int = 13
    ses_sender: str | None = None
    alarms_topic_arn: str | None = None  # set on AWS: notify reports undelivered digests here

    # API.
    public_base_url: str = "http://localhost:8000"  # canonical links, robots.txt, sitemap
    cloudfront_distribution_id: str | None = None  # set on AWS: notify invalidates after each run

    @field_validator("alert_recipients", "ikea_stores", mode="before")
    @classmethod
    def _split_commas(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
