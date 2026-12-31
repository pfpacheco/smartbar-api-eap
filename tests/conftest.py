"""Shared pytest fixtures for Smart Bar API, ORM, and guardrail tests."""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from smartbar.config import Settings
from smartbar.db import InMemoryCacheAdapter
from smartbar.main import create_app
from smartbar.models import (
    Ingredient,
    MenuItem,
    MenuItemIngredient,
    PolicyRule,
    PrepStation,
)
from smartbar.observability import metrics


@dataclass
class SeededCatalog:
    negroni_id: UUID
    peanut_sour_id: UUID
    mocktail_id: UUID
    out_of_stock_id: UUID
    missing_recipe_id: UUID


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        jwt_secret_key="test-secret-key-at-least-32-bytes-long",
        redis_enabled=False,
        elasticsearch_enabled=False,
        pos_standalone_kds_mode=True,
    )


@pytest.fixture
def app(test_settings: Settings) -> Generator[FastAPI]:
    metrics.reset()
    application = create_app(
        test_settings,
        cache=InMemoryCacheAdapter(),
        create_schema=True,
    )
    yield application
    application.state.container.db.dispose()


@pytest.fixture
def client(app: FastAPI) -> Generator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def seeded_catalog(app: FastAPI) -> SeededCatalog:
    db = next(app.state.container.db.session())
    try:
        gin = Ingredient(name="London Dry Gin", allergen_code=None, unit_cost=Decimal("2.50"))
        vermouth = Ingredient(
            name="Sweet Vermouth", allergen_code="SULFITES", unit_cost=Decimal("1.20")
        )
        peanut_syrup = Ingredient(
            name="Peanut Orgeat", allergen_code="PEANUTS", unit_cost=Decimal("0.80")
        )
        citrus = Ingredient(name="Fresh Lime Juice", allergen_code=None, unit_cost=Decimal("0.50"))

        negroni = MenuItem(
            name="Classic Negroni",
            category="cocktail",
            base_price=Decimal("14.00"),
            abv=24.0,
            standard_drinks=1.5,
            flavor_tags=["bitter", "citrus", "botanical"],
            in_stock=True,
            prep_station=PrepStation.COCKTAIL,
        )
        peanut_sour = MenuItem(
            name="Roasted Peanut Sour",
            category="cocktail",
            base_price=Decimal("15.00"),
            abv=18.0,
            standard_drinks=1.2,
            flavor_tags=["nutty", "citrus"],
            in_stock=True,
            prep_station=PrepStation.COCKTAIL,
        )
        mocktail = MenuItem(
            name="Yuzu Spritz Zero",
            category="mocktail",
            base_price=Decimal("9.00"),
            abv=0.0,
            standard_drinks=0.0,
            flavor_tags=["citrus", "refreshing", "non-alcoholic"],
            in_stock=True,
            prep_station=PrepStation.MOCKTAIL,
        )
        out_of_stock = MenuItem(
            name="Draft Pilsner",
            category="beer",
            base_price=Decimal("8.00"),
            abv=5.0,
            standard_drinks=1.0,
            flavor_tags=["crisp", "malty"],
            in_stock=False,
            prep_station=PrepStation.DRAFT,
        )
        missing_recipe = MenuItem(
            name="Chef Mystery Shot",
            category="cocktail",
            base_price=Decimal("11.00"),
            abv=30.0,
            standard_drinks=1.0,
            flavor_tags=["spicy"],
            in_stock=True,
            prep_station=PrepStation.COCKTAIL,
        )

        db.add_all(
            [
                gin,
                vermouth,
                peanut_syrup,
                citrus,
                negroni,
                peanut_sour,
                mocktail,
                out_of_stock,
                missing_recipe,
            ]
        )
        db.flush()

        db.add_all(
            [
                MenuItemIngredient(menu_item_id=negroni.id, ingredient_id=gin.id, quantity_ml=30),
                MenuItemIngredient(
                    menu_item_id=negroni.id, ingredient_id=vermouth.id, quantity_ml=30
                ),
                MenuItemIngredient(
                    menu_item_id=peanut_sour.id, ingredient_id=gin.id, quantity_ml=45
                ),
                MenuItemIngredient(
                    menu_item_id=peanut_sour.id, ingredient_id=peanut_syrup.id, quantity_ml=20
                ),
                MenuItemIngredient(
                    menu_item_id=mocktail.id, ingredient_id=citrus.id, quantity_ml=40
                ),
                PolicyRule(
                    rule_id="default-pacing",
                    rule_type="PACING_CAP",
                    threshold=3.0,
                    window_minutes=120,
                    active=True,
                ),
            ]
        )
        db.commit()
        return SeededCatalog(
            negroni_id=negroni.id,
            peanut_sour_id=peanut_sour.id,
            mocktail_id=mocktail.id,
            out_of_stock_id=out_of_stock.id,
            missing_recipe_id=missing_recipe.id,
        )
    finally:
        db.close()
