from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator


class RFQCreate(BaseModel):
    reference: str = Field(min_length=2, max_length=50)
    name: str = Field(min_length=3, max_length=160)
    service_date: datetime
    starts_at: datetime
    close_at: datetime
    forced_close_at: datetime
    currency: str = Field(default="USD", min_length=3, max_length=3)
    trigger_window_minutes: int = Field(gt=0)
    extension_minutes: int = Field(gt=0)
    triggers: list[str] = Field(min_length=1)
    supplier_organization_ids: list[int] = Field(min_length=1)

    @field_validator("service_date", "starts_at", "close_at", "forced_close_at")
    @classmethod
    def dates_need_a_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Include a timezone with the date and time.")
        return value


class BidCreate(BaseModel):
    freight: Decimal = Field(ge=0)
    origin: Decimal = Field(ge=0)
    destination: Decimal = Field(ge=0)
    transit_days: int = Field(ge=0)
    valid_until: datetime

    @field_validator("valid_until")
    @classmethod
    def quote_date_needs_a_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Include a timezone with the date and time.")
        return value
