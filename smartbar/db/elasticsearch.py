"""Elasticsearch 8.x low-latency menu search adapter with graceful MySQL fallback."""

from __future__ import annotations

from typing import Any

from elasticsearch import ApiError, Elasticsearch, TransportError

from smartbar.logging import get_logger

logger = get_logger("smartbar.elasticsearch")


class ElasticsearchAdapter:
    """Thin wrapper over Elasticsearch 8.x menu_items_v1 and flavor_pairings_v1."""

    def __init__(
        self,
        *,
        url: str,
        api_key: str | None = None,
        enabled: bool = False,
        menu_index: str = "menu_items_v1",
        pairings_index: str = "flavor_pairings_v1",
    ) -> None:
        self.enabled = enabled
        self.menu_index = menu_index
        self.pairings_index = pairings_index
        self._client: Elasticsearch | None = None
        if enabled:
            kwargs: dict[str, Any] = {"hosts": [url], "request_timeout": 1.0}
            if api_key:
                kwargs["api_key"] = api_key
            self._client = Elasticsearch(**kwargs)

    def ping(self) -> bool:
        if not self.enabled or self._client is None:
            return False
        try:
            return bool(self._client.ping())
        except ApiError, TransportError, OSError:
            return False

    def index_menu_item(self, doc: dict[str, Any]) -> bool:
        """Index or update a menu item document in menu_items_v1."""
        if not self.enabled or self._client is None:
            return False
        try:
            self._client.index(index=self.menu_index, id=str(doc["id"]), document=doc)
            return True
        except (ApiError, TransportError, OSError) as exc:
            logger.warning("es_index_failed", error=str(exc), menu_item_id=str(doc.get("id")))
            return False

    def search_menu(
        self,
        *,
        query: str | None = None,
        tags: list[str] | None = None,
        max_abv: float | None = None,
        exclude_allergens: list[str] | None = None,
        only_in_stock: bool = True,
        size: int = 50,
    ) -> list[dict[str, Any]] | None:
        """Return matching documents, or None when ES is disabled/unavailable."""
        if not self.enabled or self._client is None:
            return None
        must: list[dict[str, Any]] = []
        filters: list[dict[str, Any]] = []
        must_not: list[dict[str, Any]] = []

        if query:
            must.append(
                {
                    "multi_match": {
                        "query": query,
                        "fields": ["name^3", "category^2", "flavor_tags^2", "base_spirit"],
                        "fuzziness": "AUTO",
                    }
                }
            )
        if only_in_stock:
            filters.append({"term": {"in_stock": True}})
        if tags:
            filters.append({"terms": {"flavor_tags": [t.lower() for t in tags]}})
        if max_abv is not None:
            filters.append({"range": {"abv": {"lte": max_abv}}})
        if exclude_allergens:
            must_not.append({"terms": {"allergen_codes": [a.upper() for a in exclude_allergens]}})

        body: dict[str, Any] = {
            "query": {
                "bool": {
                    "must": must or [{"match_all": {}}],
                    "filter": filters,
                    "must_not": must_not,
                }
            },
            "size": size,
        }
        try:
            response = self._client.search(index=self.menu_index, body=body)
            hits = response.get("hits", {}).get("hits", [])
            return [hit["_source"] for hit in hits if "_source" in hit]
        except (ApiError, TransportError, OSError) as exc:
            logger.warning("es_search_fallback_to_mysql", error=str(exc))
            return None
