import re
from datetime import datetime, timezone

from pydantic import AnyHttpUrl, BaseModel, Field, field_validator, model_validator

ALIAS_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{3,32}$")
RESERVED_CODES = frozenset(
    {
        "api",
        "docs",
        "redoc",
        "openapi.json",
        "health",
        "analytics",
        "urls",
        "shorten",
        "static",
        "favicon.ico",
    }
)


class ShortenRequest(BaseModel):
    """Payload to create a new short URL."""

    url: AnyHttpUrl = Field(..., description="Destination HTTP/HTTPS URL to shorten.")
    custom_alias: str | None = Field(
        default=None,
        min_length=3,
        max_length=32,
        description="Optional custom short code (3-32 alphanumeric, '-' or '_' characters).",
    )
    expires_in_seconds: int | None = Field(
        default=None,
        ge=1,
        le=315_360_000,  # Up to 10 years
        description="Optional relative expiration time in seconds.",
    )
    expires_at: datetime | None = Field(
        default=None,
        description="Optional absolute UTC expiration timestamp.",
    )

    @field_validator("custom_alias")
    @classmethod
    def validate_custom_alias(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not ALIAS_PATTERN.match(cleaned):
            raise ValueError(
                "custom_alias must be 3-32 characters using only letters, digits, '-' or '_'"
            )
        if cleaned.lower() in RESERVED_CODES:
            raise ValueError(f"'{cleaned}' is a reserved keyword and cannot be used")
        return cleaned

    @model_validator(mode="after")
    def validate_expiration(self) -> "ShortenRequest":
        if self.expires_in_seconds is not None and self.expires_at is not None:
            raise ValueError("Provide either 'expires_in_seconds' or 'expires_at', not both")
        if self.expires_at is not None:
            target = (
                self.expires_at.replace(tzinfo=timezone.utc)
                if self.expires_at.tzinfo is None
                else self.expires_at.astimezone(timezone.utc)
            )
            if target <= datetime.now(timezone.utc):
                raise ValueError("'expires_at' must be in the future")
            self.expires_at = target
        return self


class ShortenResponse(BaseModel):
    """Response returned when a short URL is created."""

    short_code: str
    short_url: str
    original_url: str
    is_custom_alias: bool
    created_at: datetime
    expires_at: datetime | None = None


class URLMetadataResponse(BaseModel):
    """Metadata for a shortened URL."""

    short_code: str
    short_url: str
    original_url: str
    is_custom_alias: bool
    click_count: int
    is_active: bool
    is_expired: bool
    created_at: datetime
    expires_at: datetime | None = None


class DailyClickCount(BaseModel):
    date: str
    clicks: int


class ReferrerStat(BaseModel):
    referer: str
    clicks: int


class RecentClick(BaseModel):
    clicked_at: datetime
    ip_address: str | None = None
    user_agent: str | None = None
    referer: str | None = None


class AnalyticsResponse(BaseModel):
    """Aggregated click analytics for a short URL."""

    short_code: str
    original_url: str
    total_clicks: int
    clicks_last_24h: int
    clicks_last_7d: int
    is_active: bool
    is_expired: bool
    created_at: datetime
    expires_at: datetime | None = None
    daily_clicks: list[DailyClickCount]
    top_referrers: list[ReferrerStat]
    recent_clicks: list[RecentClick]


class HealthResponse(BaseModel):
    status: str
    postgres: str
    redis: str
