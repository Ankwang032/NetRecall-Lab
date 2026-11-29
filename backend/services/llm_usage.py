"""LLM 사용량 기록과 하루 호출 상한 (설계서 §C).

기록과 상한 검사는 제공자를 감싸는 이 한 곳에서 한다. 서비스는 용도만 넘긴다.
기록은 서비스의 트랜잭션과 따로 바로 커밋한다. 평가가 실패해 아무것도 저장하지 않아도 쓴 토큰은 남아야 한다.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.core.time import KST, to_kst
from backend.models import LLMCall
from backend.models.concept import utcnow
from integrations.llm import LLMError, LLMProvider, T, Usage

DEFAULT_DAILY_LIMIT = 100
USAGE_DAYS = 7  # 대시보드의 최근 토큰 사용량 (§E-3)


class LLMLimitReached(Exception):
    """오늘 호출 수가 상한에 닿았다. 호출하지 않았다. LLMError가 아니라서 API에서 502가 아닌 429가 된다."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"오늘 AI 호출 한도({limit}회)를 다 썼습니다. 한국 시간 자정에 초기화됩니다.")
        self.limit = limit


class TrackedLLM:
    """제공자를 감싸 호출마다 llm_calls에 한 행을 남기고, 하루 상한을 넘으면 부르지 않는다."""

    def __init__(
        self, provider: LLMProvider, session_factory: sessionmaker[Session], daily_limit: int,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self.provider = provider
        self.daily_limit = daily_limit
        self._session_factory = session_factory
        self._now = now

    @property
    def model(self) -> str:
        return self.provider.model

    def generate(
        self, *, system: str, prompt: str, schema: type[T], purpose: str, prompt_version: str | None = None,
    ) -> T:
        with self._session_factory() as session:
            if calls_today(session, self._now()) >= self.daily_limit:
                raise LLMLimitReached(self.daily_limit)
        try:
            result = self.provider.complete(system=system, prompt=prompt, schema=schema)
        except LLMError as exc:
            self._record(purpose, prompt_version, "failed", exc.usage)
            raise
        self._record(purpose, prompt_version, "ok", result.usage)
        return result.value

    def _record(self, purpose: str, prompt_version: str | None, status: str, usage: Usage | None) -> None:
        with self._session_factory() as session:
            session.add(LLMCall(
                purpose=purpose, model=self.model, prompt_version=prompt_version, status=status,
                input_tokens=usage.input_tokens if usage else None,
                output_tokens=usage.output_tokens if usage else None,
                created_at=self._now(),
            ))
            session.commit()


class DayUsage(BaseModel):
    date: date  # KST 날짜
    calls: int
    input_tokens: int
    output_tokens: int


class LLMUsage(BaseModel):
    today: DayUsage
    limit: int
    days: list[DayUsage]  # 최근 7일, 오래된 날부터. 마지막이 오늘


def calls_today(session: Session, now: datetime) -> int:
    start = _day_start(to_kst(now).date())
    return session.scalar(select(func.count()).select_from(LLMCall).where(LLMCall.created_at >= start)) or 0


def usage(session: Session, now: datetime, limit: int) -> LLMUsage:
    today = to_kst(now).date()
    first = today - timedelta(days=USAGE_DAYS - 1)
    rows = session.execute(
        select(LLMCall.created_at, LLMCall.input_tokens, LLMCall.output_tokens)
        .where(LLMCall.created_at >= _day_start(first), LLMCall.created_at < _day_start(today + timedelta(days=1)))
    ).all()
    days = {first + timedelta(days=i): DayUsage(date=first + timedelta(days=i), calls=0, input_tokens=0, output_tokens=0)
            for i in range(USAGE_DAYS)}
    for created_at, input_tokens, output_tokens in rows:
        day = days[to_kst(created_at).date()]
        day.calls += 1
        day.input_tokens += input_tokens or 0
        day.output_tokens += output_tokens or 0
    return LLMUsage(today=days[today], limit=limit, days=list(days.values()))


def _day_start(day: date) -> datetime:
    """KST 날짜의 0시. DB에는 UTC로 저장하므로 UTC로 바꿔 비교한다."""
    return datetime.combine(day, time(), KST).astimezone(UTC)
