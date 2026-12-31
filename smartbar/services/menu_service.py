"""FR-003 Authoritative Menu, Recipe & Live Inventory Service."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session as SASession
from sqlalchemy.orm import selectinload

from smartbar.config import Settings
from smartbar.db.elasticsearch import ElasticsearchAdapter
from smartbar.db.redis_cache import CacheAdapter
from smartbar.models import MenuItem, MenuItemIngredient
from smartbar.observability import metrics, traced_span
from smartbar.schemas.tools import MenuItemDTO

_PRICE_TIERS = {
    "budget": (Decimal(0), Decimal(10)),
    "standard": (Decimal(10), Decimal(18)),
    "premium": (Decimal(18), Decimal(9999)),
}


class MenuService:
    """Serves MySQL-authoritative menu items accelerated by Elasticsearch and Redis."""

    def __init__(
        self,
        settings: Settings,
        cache: CacheAdapter,
        es: ElasticsearchAdapter,
    ) -> None:
        self.settings = settings
        self.cache = cache
        self.es = es

    @staticmethod
    def _to_dto(item: MenuItem) -> MenuItemDTO:
        allergens = sorted(
            {
                link.ingredient.allergen_code.upper()
                for link in item.ingredient_links
                if link.ingredient.allergen_code
            }
        )
        ingredients = [link.ingredient.name for link in item.ingredient_links]
        return MenuItemDTO(
            id=item.id,
            name=item.name,
            category=item.category,
            base_price=Decimal(item.base_price),
            abv=float(item.abv),
            standard_drinks=float(item.standard_drinks),
            flavor_tags=list(item.flavor_tags or []),
            in_stock=bool(item.in_stock),
            prep_station=item.prep_station,
            allergen_codes=allergens,
            ingredients=ingredients,
        )

    def _query_all_items(self, db: SASession) -> list[MenuItemDTO]:
        rows = db.scalars(
            select(MenuItem).options(
                selectinload(MenuItem.ingredient_links).selectinload(MenuItemIngredient.ingredient)
            )
        ).all()
        return [self._to_dto(row) for row in rows]

    def get_static_menu_snapshot(self, db: SASession) -> list[dict[str, Any]]:
        """Return cached static digital menu snapshot for <= 3.0s graceful fallback."""
        cached = self.cache.get_json("menu:snapshot:v1")
        if isinstance(cached, list):
            return cached
        items = [dto.model_dump(mode="json") for dto in self._query_all_items(db)]
        self.cache.set_json("menu:snapshot:v1", items, self.settings.menu_snapshot_ttl_seconds)
        return items

    def get_item(self, db: SASession, menu_item_id: UUID) -> MenuItemDTO | None:
        """Read-through cached menu item lookup backed by MySQL."""
        key = f"menu:item:{menu_item_id}"
        cached = self.cache.get_json(key)
        if isinstance(cached, dict):
            return MenuItemDTO.model_validate(cached)
        row = db.scalars(
            select(MenuItem)
            .options(
                selectinload(MenuItem.ingredient_links).selectinload(MenuItemIngredient.ingredient)
            )
            .where(MenuItem.id == menu_item_id)
        ).first()
        if row is None:
            return None
        dto = self._to_dto(row)
        self.cache.set_json(
            key, dto.model_dump(mode="json"), self.settings.menu_item_cache_ttl_seconds
        )
        return dto

    def search_menu(
        self,
        db: SASession,
        *,
        query: str | None = None,
        tags: list[str] | None = None,
        max_abv: float | None = None,
        exclude_allergens: list[str] | None = None,
        only_in_stock: bool = True,
    ) -> list[MenuItemDTO]:
        """Search menu using Redis cache -> Elasticsearch 8.x -> MySQL fallback."""
        with traced_span("tool_execution", {"tool_name": "search_menu"}):
            norm_tags = sorted({t.strip().lower() for t in (tags or []) if t.strip()})
            norm_excl = sorted({a.strip().upper() for a in (exclude_allergens or []) if a.strip()})
            cache_payload = json.dumps(
                {
                    "q": (query or "").strip().lower(),
                    "tags": norm_tags,
                    "max_abv": max_abv,
                    "excl": norm_excl,
                    "stock": only_in_stock,
                },
                sort_keys=True,
            )
            digest = hashlib.sha256(cache_payload.encode()).hexdigest()[:16]
            cache_key = f"search:query:{digest}"
            cached = self.cache.get_json(cache_key)
            if isinstance(cached, list):
                metrics.inc_counter(
                    "smartbar_tool_call_total", {"tool_name": "search_menu", "status": "cache_hit"}
                )
                return [MenuItemDTO.model_validate(item) for item in cached]

            # Attempt Elasticsearch read index first for low latency.
            es_hits = self.es.search_menu(
                query=query,
                tags=norm_tags or None,
                max_abv=max_abv,
                exclude_allergens=norm_excl or None,
                only_in_stock=only_in_stock,
            )
            if es_hits is not None:
                results = [MenuItemDTO.model_validate(doc) for doc in es_hits]
            else:
                # Authoritative MySQL fallback.
                q_lower = (query or "").strip().lower()
                results = []
                for dto in self._query_all_items(db):
                    if only_in_stock and not dto.in_stock:
                        continue
                    if max_abv is not None and dto.abv > max_abv:
                        continue
                    if norm_excl and (set(norm_excl) & set(dto.allergen_codes)):
                        continue
                    if norm_tags:
                        item_tags = {t.lower() for t in dto.flavor_tags}
                        if not set(norm_tags).issubset(item_tags):
                            continue
                    if q_lower:
                        haystack = " ".join(
                            [dto.name, dto.category, *dto.flavor_tags, *dto.ingredients]
                        ).lower()
                        if q_lower not in haystack:
                            continue
                    results.append(dto)

            self.cache.set_json(
                cache_key,
                [dto.model_dump(mode="json") for dto in results],
                self.settings.search_cache_ttl_seconds,
            )
            metrics.inc_counter(
                "smartbar_tool_call_total", {"tool_name": "search_menu", "status": "ok"}
            )
            return results

    def recommend(
        self,
        db: SASession,
        *,
        flavor_notes: list[str] | None = None,
        base_spirit: str | None = None,
        price_tier: str | None = None,
        exclude_allergens: list[str] | None = None,
        limit: int = 5,
    ) -> list[MenuItemDTO]:
        """Recommend only in-stock drinks matching flavor notes, spirit, and price tier."""
        with traced_span("tool_execution", {"tool_name": "get_recommendation"}):
            candidates = self.search_menu(
                db,
                exclude_allergens=exclude_allergens,
                only_in_stock=True,
            )
            notes = {n.strip().lower() for n in (flavor_notes or []) if n.strip()}
            spirit = (base_spirit or "").strip().lower()
            tier_bounds = _PRICE_TIERS.get(price_tier or "")

            scored: list[tuple[int, MenuItemDTO]] = []
            for dto in candidates:
                if tier_bounds and not (tier_bounds[0] <= dto.base_price < tier_bounds[1]):
                    continue
                if spirit:
                    spirit_haystack = " ".join(
                        [dto.name, *dto.ingredients, *dto.flavor_tags]
                    ).lower()
                    if spirit not in spirit_haystack:
                        continue
                item_tags = {t.lower() for t in dto.flavor_tags}
                score = len(notes & item_tags) if notes else 1
                scored.append((score, dto))

            scored.sort(key=lambda pair: (-pair[0], pair[1].name))
            results = [dto for _, dto in scored[:limit]]
            metrics.inc_counter(
                "smartbar_tool_call_total", {"tool_name": "get_recommendation", "status": "ok"}
            )
            return results

    def toggle_stock(self, db: SASession, menu_item_id: UUID, in_stock: bool) -> MenuItemDTO | None:
        """Update stock status in MySQL, invalidate caches, and re-index in Elasticsearch."""
        row = db.scalars(
            select(MenuItem)
            .options(
                selectinload(MenuItem.ingredient_links).selectinload(MenuItemIngredient.ingredient)
            )
            .where(MenuItem.id == menu_item_id)
        ).first()
        if row is None:
            return None
        row.in_stock = in_stock
        db.commit()
        db.refresh(row)

        dto = self._to_dto(row)
        self.cache.delete(f"menu:item:{menu_item_id}")
        self.cache.delete("menu:snapshot:v1")
        self.cache.delete_prefix("search:query:")
        self.es.index_menu_item(dto.model_dump(mode="json"))
        return dto
