"""Strict Pydantic schemas and JSON Schema contracts for all spec.yml llm_tools."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

import jsonschema  # type: ignore[import-untyped]
from annotated_types import Ge, Le
from pydantic import BaseModel, ConfigDict, Field

from smartbar.models.enums import PrepStation


class ToolModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecommendRequest(ToolModel):
    flavor_notes: list[str] = Field(default_factory=list)
    base_spirit: str | None = None
    price_tier: Literal["budget", "standard", "premium"] | None = None
    exclude_allergens: list[str] = Field(default_factory=list)


class OrderItemInput(ToolModel):
    menu_item_id: UUID
    quantity: Annotated[int, Ge.__ge__(1), Le.__le__(20)]
    modifiers: dict[str, Any] = Field(default_factory=dict)


class ValidateOrderRequest(ToolModel):
    items: list[OrderItemInput] = Field(min_length=1)
    table_id: str = Field(min_length=1, max_length=64)
    guest_id: str | None = None
    exclude_allergens: list[str] = Field(default_factory=list)
    guest_message: str | None = None


class UpdateTabRequest(ToolModel):
    action: Literal["add", "remove", "replace"] = "add"
    line_items: list[OrderItemInput] = Field(min_length=1)


class SubmitOrderRequest(ToolModel):
    tab_id: UUID
    priority: Literal["normal", "rush"] = "normal"
    notes: str | None = Field(default=None, max_length=500)
    items: list[OrderItemInput] | None = None
    exclude_allergens: list[str] = Field(default_factory=list)
    guest_message: str | None = None


class EscalateRequest(ToolModel):
    reason: str = Field(min_length=1, max_length=128)
    table_id: str = Field(min_length=1, max_length=64)
    transcript_summary: str = Field(min_length=1, max_length=1000)
    session_id: UUID | None = None


class MenuItemDTO(BaseModel):
    id: UUID
    name: str
    category: str
    base_price: Decimal
    abv: float
    standard_drinks: float
    flavor_tags: list[str]
    in_stock: bool
    prep_station: PrepStation
    allergen_codes: list[str] = Field(default_factory=list)
    ingredients: list[str] = Field(default_factory=list)


TOOL_JSON_SCHEMAS: dict[str, dict[str, Any]] = {
    "search_menu": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "query": {"type": ["string", "null"]},
            "tags": {"type": "array", "items": {"type": "string"}},
            "max_abv": {"type": ["number", "null"], "minimum": 0, "maximum": 100},
            "exclude_allergens": {"type": "array", "items": {"type": "string"}},
        },
    },
    "get_recommendation": RecommendRequest.model_json_schema(),
    "validate_order": ValidateOrderRequest.model_json_schema(),
    "update_tab": UpdateTabRequest.model_json_schema(),
    "submit_to_bar": SubmitOrderRequest.model_json_schema(),
    "escalate_to_staff": EscalateRequest.model_json_schema(),
}


def validate_tool_arguments(tool_name: str, arguments: dict[str, Any]) -> None:
    """Validate LLM tool arguments against strict JSON schema before execution."""
    schema = TOOL_JSON_SCHEMAS.get(tool_name)
    if schema is None:
        raise ValueError(f"Unknown LLM tool: {tool_name}")
    jsonschema.validate(instance=arguments, schema=schema)
