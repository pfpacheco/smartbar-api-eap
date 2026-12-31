"""Initial Smart Bar schema with MySQL 8.4 multi-valued JSON index support.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-30
"""

from __future__ import annotations

from alembic import op
from smartbar.models import Base

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
    if bind.dialect.name == "mysql":
        op.execute(
            "CREATE INDEX idx_menu_flavor_tags_mv "
            "ON menu_items ((CAST(flavor_tags AS CHAR(64) ARRAY)))"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "mysql":
        op.execute("DROP INDEX idx_menu_flavor_tags_mv ON menu_items")
    Base.metadata.drop_all(bind=bind)
