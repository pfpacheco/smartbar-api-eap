"""Menu search, recommendation, static fallback, and live inventory endpoints."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from smartbar.api.deps import ContainerDep, DBSessionDep, GuestOrAnyDep, StaffDep
from smartbar.schemas.api import StockToggleRequest
from smartbar.schemas.tools import MenuItemDTO, RecommendRequest

router = APIRouter(prefix="/api/v1", tags=["menu"])


@router.get("/menu", response_model=list[MenuItemDTO])
def search_menu(
    _principal: GuestOrAnyDep,
    db: DBSessionDep,
    container: ContainerDep,
    query: Annotated[str | None, Query()] = None,
    tags: Annotated[list[str] | None, Query(alias="tags[]")] = None,
    max_abv: Annotated[float | None, Query(ge=0, le=100)] = None,
    exclude_allergens: Annotated[list[str] | None, Query(alias="exclude_allergens[]")] = None,
) -> list[MenuItemDTO]:
    return container.menu.search_menu(
        db,
        query=query,
        tags=tags,
        max_abv=max_abv,
        exclude_allergens=exclude_allergens,
        only_in_stock=True,
    )


@router.get("/menu/static")
def static_menu_fallback(db: DBSessionDep, container: ContainerDep) -> dict[str, Any]:
    return {"items": container.menu.get_static_menu_snapshot(db)}


@router.post("/recommend", response_model=list[MenuItemDTO])
def get_recommendation(
    req: RecommendRequest,
    _principal: GuestOrAnyDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> list[MenuItemDTO]:
    return container.menu.recommend(
        db,
        flavor_notes=req.flavor_notes,
        base_spirit=req.base_spirit,
        price_tier=req.price_tier,
        exclude_allergens=req.exclude_allergens,
    )


@router.patch("/menu/{menu_item_id}/stock", response_model=MenuItemDTO)
def toggle_menu_item_stock(
    menu_item_id: UUID,
    req: StockToggleRequest,
    _principal: StaffDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> MenuItemDTO:
    updated = container.menu.toggle_stock(db, menu_item_id, req.in_stock)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Menu item {menu_item_id} not found",
        )
    return updated
