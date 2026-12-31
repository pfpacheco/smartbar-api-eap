"""Python StrEnums matching spec.yml relational column enums."""

from __future__ import annotations

from enum import StrEnum


class PrepStation(StrEnum):
    """Kitchen/bar fulfillment station for confirmed order tickets."""

    DRAFT = "DRAFT"
    COCKTAIL = "COCKTAIL"
    MOCKTAIL = "MOCKTAIL"
    KITCHEN = "KITCHEN"


class TabStatus(StrEnum):
    """Lifecycle states for a guest tab."""

    OPEN = "OPEN"
    VALIDATING = "VALIDATING"
    PREPARING = "PREPARING"
    SERVED = "SERVED"
    ESCALATED = "ESCALATED"
    CLOSED = "CLOSED"


class SessionChannel(StrEnum):
    """Supported guest interaction channels."""

    QR_WEB = "QR_WEB"
    VOICE_KIOSK = "VOICE_KIOSK"
