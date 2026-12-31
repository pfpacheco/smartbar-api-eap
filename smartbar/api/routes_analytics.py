"""FR-007 Anonymized operational analytics endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from smartbar.api.deps import ContainerDep, DBSessionDep, StaffDep
from smartbar.schemas.api import AnalyticsSummaryResponse

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


@router.get("/summary", response_model=AnalyticsSummaryResponse)
def get_analytics_summary(
    _principal: StaffDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> AnalyticsSummaryResponse:
    return container.analytics.summary(db)
