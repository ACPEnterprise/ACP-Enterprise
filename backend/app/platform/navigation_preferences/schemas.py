from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


class NavigationPreferenceWrite(BaseModel):
    item_order: list[str] = Field(default_factory=list, max_length=200)
    more_item_ids: list[str] = Field(default_factory=list, max_length=200)
    expected_version: int | None = Field(default=None, ge=0)

    @field_validator("item_order", "more_item_ids")
    @classmethod
    def validate_ids(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Navigation item IDs must be unique.")
        if any(not item or len(item) > 100 for item in value):
            raise ValueError("Navigation item IDs are invalid.")
        return value

    @model_validator(mode="after")
    def validate_more_items_are_ordered(self) -> "NavigationPreferenceWrite":
        if not set(self.more_item_ids).issubset(self.item_order):
            raise ValueError("More navigation items must be present in item_order.")
        return self


class NavigationPreferenceResponse(BaseModel):
    user_id: UUID
    company_id: UUID
    item_order: list[str]
    more_item_ids: list[str]
    version: int
    updated_at: datetime | None
