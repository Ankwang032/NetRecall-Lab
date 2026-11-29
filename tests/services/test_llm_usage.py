from datetime import UTC, date, datetime

import pytest
from pydantic import BaseModel
from sqlalchemy import select

from backend.database import init_db, make_engine, make_session_factory
from backend.models import LLMCall
from backend.services.llm_usage import LLMLimitReached, TrackedLLM, calls_today, usage
from integrations.llm import LLMError, Usage
from tests.fakes import FakeLLM


class Answer(BaseModel):
    value: int


# KST 11-29 00:30 = UTC 11-28 15:30. 하루는 KST 0시에 바뀐다
NOW = datetime(2026, 11, 28, 15, 30, tzinfo=UTC)


@pytest.fixture
def factory(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    yield make_session_factory(engine)
    engine.dispose()


def tracked(factory, *responses, limit=100, now=NOW, usage=Usage(100, 20)):
    return TrackedLLM(FakeLLM(*responses, usage=usage), factory, limit, now=lambda: now)


def generate(llm, purpose="evaluate", prompt_version="v1"):
    return llm.generate(system="s", prompt="p", schema=Answer, purpose=purpose, prompt_version=prompt_version)


def rows(factory):
    with factory() as session:
        return [(c.purpose, c.model, c.prompt_version, c.status, c.input_tokens, c.output_tokens)
                for c in session.scalars(select(LLMCall).order_by(LLMCall.id))]


def test_records_successful_call(factory):
    llm = tracked(factory, Answer(value=1))
    assert generate(llm) == Answer(value=1)
    assert llm.model == "fake-model"
    assert rows(factory) == [("evaluate", "fake-model", "v1", "ok", 100, 20)]


def test_records_failed_call_with_and_without_usage(factory):
    llm = tracked(factory, LLMError("거절", Usage(50, 3)), LLMError("연결 끊김"))
    for _ in range(2):
        with pytest.raises(LLMError):
            generate(llm, purpose="extract", prompt_version=None)
    assert rows(factory) == [
        ("extract", "fake-model", None, "failed", 50, 3),      # 응답을 받은 실패는 토큰을 남긴다
        ("extract", "fake-model", None, "failed", None, None),  # 응답을 받지 못한 실패는 비운다
    ]


def test_provider_without_usage_leaves_tokens_empty(factory):
    generate(tracked(factory, Answer(value=1), usage=None))
    assert rows(factory) == [("evaluate", "fake-model", "v1", "ok", None, None)]


def test_limit_counts_failed_calls_and_stops_before_calling(factory):
    llm = tracked(factory, LLMError("실패"), Answer(value=1), Answer(value=2), limit=2)
    with pytest.raises(LLMError):
        generate(llm)
    generate(llm)
    with pytest.raises(LLMLimitReached, match=r"오늘 AI 호출 한도\(2회\)를 다 썼습니다"):
        generate(llm)
    assert len(llm.provider.calls) == 2  # 상한에 닿으면 부르지 않는다
    assert len(rows(factory)) == 2       # 막힌 요청은 기록하지 않는다


def test_limit_resets_at_kst_midnight(factory):
    before_midnight = datetime(2026, 11, 28, 14, 59, tzinfo=UTC)  # KST 11-28 23:59
    generate(tracked(factory, Answer(value=1), limit=1, now=before_midnight))
    with factory() as session:
        assert calls_today(session, before_midnight) == 1
        assert calls_today(session, NOW) == 0
    assert generate(tracked(factory, Answer(value=2), limit=1)) == Answer(value=2)


def test_usage_sums_today_and_last_seven_days(factory):
    with factory() as session:
        for at, tokens in [
            (datetime(2026, 11, 28, 15, 0, tzinfo=UTC), (100, 20)),   # KST 11-29 00:00 (오늘)
            (datetime(2026, 11, 28, 15, 10, tzinfo=UTC), None),       # 오늘, 토큰 없음
            (datetime(2026, 11, 28, 14, 59, tzinfo=UTC), (7, 1)),     # KST 11-28 23:59 (어제)
            (datetime(2026, 11, 22, 15, 0, tzinfo=UTC), (5, 5)),      # KST 11-23 (7일 중 첫날)
            (datetime(2026, 11, 22, 14, 59, tzinfo=UTC), (9, 9)),     # KST 11-22 (범위 밖)
        ]:
            session.add(LLMCall(purpose="evaluate", model="m", status="ok", created_at=at,
                                input_tokens=tokens and tokens[0], output_tokens=tokens and tokens[1]))
        session.commit()
        result = usage(session, NOW, 100)
    assert result.limit == 100
    assert (result.today.date, result.today.calls, result.today.input_tokens, result.today.output_tokens) == (
        date(2026, 11, 29), 2, 100, 20)
    assert [d.date for d in result.days] == [date(2026, 11, d) for d in range(23, 30)]
    assert [(d.calls, d.input_tokens) for d in result.days] == [(1, 5), (0, 0), (0, 0), (0, 0), (0, 0), (1, 7), (2, 100)]
