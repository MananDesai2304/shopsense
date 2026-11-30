"""The intent engine's output: one of 15 intents plus the fields the shopper stated (spec 004)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

Intent = Literal[
    "product_search",
    "ask_clarification",
    "product_detail",
    "compare_products",
    "recommendation",
    "availability",
    "policy_question",
    "shipping_question",
    "order_status",
    "return_request",
    "complaint",
    "human_handoff",
    "greeting",
    "off_topic",
    "other",
]


class IntentResult(BaseModel):
    # Strict mode: every field is required with no default, "not stated" is an explicit null,
    # and no extra keys are allowed.
    model_config = ConfigDict(extra="forbid")

    intent: Intent
    product_type: str | None
    color: str | None
    material: str | None
    exclude: list[str] | None
    size: str | None
    seating_capacity: int | None
    min_price: int | None
    max_price: int | None
    product_ids: list[str] | None
    order_id: str | None

    @model_validator(mode="after")
    def prices_make_sense(self) -> "IntentResult":
        for price in (self.min_price, self.max_price):
            if price is not None and price <= 0:
                raise ValueError("prices must be positive")
        if (
            self.min_price is not None
            and self.max_price is not None
            and self.min_price > self.max_price
        ):
            raise ValueError("min_price is greater than max_price")
        return self
