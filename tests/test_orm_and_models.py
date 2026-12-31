"""SQLAlchemy ORM model integrity, relationship, and constraint tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from smartbar.db import DatabaseManager
from smartbar.models import (
    Ingredient,
    MenuItem,
    MenuItemIngredient,
    OrderLineItem,
    PolicyRule,
    PrepStation,
    Session,
    SessionChannel,
    Tab,
    TabStatus,
)


def test_orm_relationships_and_idempotency_uniqueness() -> None:
    db_mgr = DatabaseManager("sqlite:///:memory:")
    db_mgr.create_schema()
    db = next(db_mgr.session())
    try:
        ing = Ingredient(name="Agave", allergen_code=None, unit_cost=Decimal("0.40"))
        drink = MenuItem(
            name="Paloma Zero",
            category="mocktail",
            base_price=Decimal("8.50"),
            abv=0.0,
            standard_drinks=0.0,
            flavor_tags=["citrus", "tart"],
            in_stock=True,
            prep_station=PrepStation.MOCKTAIL,
        )
        tab = Tab(table_id="T-05", status=TabStatus.OPEN, guest_verified_age=False)
        rule = PolicyRule(rule_id="cap-default", rule_type="PACING_CAP", threshold=3.0)
        db.add_all([ing, drink, tab, rule])
        db.flush()

        db.add(MenuItemIngredient(menu_item_id=drink.id, ingredient_id=ing.id, quantity_ml=15.0))
        db.add(
            Session(
                tab_id=tab.tab_id,
                channel=SessionChannel.QR_WEB,
                language="en",
                expires_at=datetime.now(UTC) + timedelta(hours=2),
            )
        )
        db.add(
            OrderLineItem(
                tab_id=tab.tab_id,
                menu_item_id=drink.id,
                quantity=1,
                unit_price=Decimal("8.50"),
                idempotency_key="unique-key-1",
            )
        )
        db.commit()

        db.refresh(drink)
        assert len(drink.ingredients) == 1
        assert drink.ingredients[0].name == "Agave"

        db.add(
            OrderLineItem(
                tab_id=tab.tab_id,
                menu_item_id=drink.id,
                quantity=1,
                unit_price=Decimal("8.50"),
                idempotency_key="unique-key-1",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
    finally:
        db.rollback()
        db.close()
        db_mgr.dispose()
