from datetime import datetime
import re
from typing import Dict, List, Optional
from pydantic import BaseModel, HttpUrl, Field, field_validator


ALIAS_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{3,30}$")


class ShortenRequest(BaseModel):
    target_url: HttpUrl
    custom_alias: Optional[str] = None
    ttl_seconds: Optional[int] = Field(default=None, gt=0)

    @field_validator("custom_alias")
    @classmethod
    def validate_alias(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not ALIAS_PATTERN.match(v):
            raise ValueError(
                "custom_alias must be 3-30 characters and contain only letters, numbers, hyphens, or underscores."
            )
        return v


class ShortenResponse(BaseModel):
    code: str
    short_url: str
    target_url: str
    expires_at: Optional[datetime] = None


class DailyClick(BaseModel):
    date: str
    count: int


class ReferrerCount(BaseModel):
    referrer: str
    count: int


class StatsResponse(BaseModel):
    code: str
    target_url: str
    total_clicks: int
    daily_trends: List[DailyClick]
    top_referrers: List[ReferrerCount]
    os_breakdown: Dict[str, int]
