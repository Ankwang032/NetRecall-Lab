"""LLM 사용량 API (설계서 §C). 키가 없어도 기록은 읽을 수 있다."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.api.deps import get_session
from backend.models.concept import utcnow
from backend.services import llm_usage

router = APIRouter(prefix="/llm")
SessionDep = Annotated[Session, Depends(get_session)]


@router.get("/usage")
def get_usage(request: Request, session: SessionDep) -> llm_usage.LLMUsage:
    return llm_usage.usage(session, utcnow(), request.app.state.llm_daily_limit)
