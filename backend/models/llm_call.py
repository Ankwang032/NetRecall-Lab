"""LLM 호출 기록 (설계서 §C). 다른 테이블과 연결하지 않고 사용량·하루 상한을 세는 데만 쓴다."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class LLMCall(Base):
    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    purpose: Mapped[str] = mapped_column(String(32))  # evaluate | variant | difficulty | extract
    model: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str | None] = mapped_column(String(32))  # 형식 맞추기(extract)는 버전이 없다
    # 응답을 받지 못한 실패(연결 오류, 시간 초과)와 사용량을 알려 주지 않는 제공자(Gemini)는 비운다
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(16))  # ok | failed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
