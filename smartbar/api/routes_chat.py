"""FR-001/FR-002 Guest QR Web Chat SSE streaming endpoint."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse

from smartbar.api.deps import ContainerDep, DBSessionDep, GuestOrServiceDep
from smartbar.schemas.api import ChatRequest

router = APIRouter(prefix="/api/v1", tags=["chat"])


@router.post("/chat")
async def chat_stream(
    req: ChatRequest,
    principal: GuestOrServiceDep,
    db: DBSessionDep,
    container: ContainerDep,
) -> StreamingResponse:
    session_id_str = principal.session_id or principal.sub
    if not container.cache.allow_rate_limit(
        "chat",
        session_id_str,
        container.settings.chat_rate_limit_per_min,
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Chat rate limit exceeded",
        )
    try:
        session_id = UUID(session_id_str)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid session_id in token",
        ) from exc

    stream = container.llm.stream_chat(
        db,
        session_id=session_id,
        table_id=principal.table_id or "UNKNOWN",
        message=req.message,
        language=req.language,
        exclude_allergens=req.exclude_allergens,
        simulate_timeout=req.simulate_llm_timeout,
    )
    return StreamingResponse(stream, media_type="text/event-stream")
