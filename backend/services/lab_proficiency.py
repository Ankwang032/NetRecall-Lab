"""실습 숙련도: 시나리오별 단계와 다시 할 때 (FSRS와 별도, D75).

새 기록을 만들지 않고 실행 기록에서 계산한다. 단계는 이력을 요약한 이름일 뿐 점수가 아니다(§D-2).

- 혼자 통과: 보통·어려움 수준에서 힌트 없이 통과. 도움받은 통과: 쉬움 수준이거나 힌트를 봤다.
- 단계: new(안 해 봄) → practicing(통과 없음) → assisted(도움받은 통과만) → solo(혼자 통과)
  → familiar(서로 다른 날 혼자 통과 2번 이상).
- 다시 할 때: 혼자 통과하면 7 → 14 → 30일(30일에서 멈춤). 실패(포기·시간 초과)나 도움받은 통과는 7일부터 다시.
  진행 중인 실행과 배포 실패는 세지 않는다.
- 추천 도움 수준(D76): 연습 중이면 쉬움, 도움받아 통과면 보통, 혼자 통과 이상이면 어려움, 안 해 봤으면 보통.
  마지막 결과가 실패(포기·시간 초과)면 한 단계 낮춘다(D77, 쉬움 아래는 없다).
- 다음 실습(D76): 다시 할 때가 가장 오래 지난 실습 → 취약 개념에 연결된 안 해 본 실습 → 안 해 본 실습.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.time import to_kst
from backend.models import LabAttempt, LabHint, LabRun

INTERVALS = (7, 14, 30)  # 일
SUGGESTED_LEVEL = {"new": "normal", "practicing": "easy", "assisted": "normal", "solo": "hard", "familiar": "hard"}
LEVELS = ("easy", "normal", "hard")


@dataclass(frozen=True)
class RunOutcome:
    at: datetime    # 통과한 검증 시각, 실패면 끝난 시각
    passed: bool
    solo: bool      # 보통·어려움 수준에서 힌트 없이 통과


@dataclass(frozen=True)
class Proficiency:
    stage: str                 # new | practicing | assisted | solo | familiar
    retry_at: datetime | None  # 다시 할 때(UTC). 안 해 봤으면 없다
    last_failed: bool = False  # 마지막 결과가 실패(포기·시간 초과)

    @property
    def suggested_level(self) -> str:
        level = LEVELS.index(SUGGESTED_LEVEL[self.stage])
        return LEVELS[max(level - 1, 0) if self.last_failed else level]


NEW = Proficiency("new", None)


@dataclass(frozen=True)
class NextLab:
    scenario_id: str
    reason: str          # retry(다시 할 때가 지남) | weak_concept(취약 개념에 연결된 안 해 본 실습) | new(안 해 본 실습)
    concepts: list[str]  # weak_concept이면 걸린 취약 개념 id


def proficiency(outcomes: list[RunOutcome]) -> Proficiency:
    """outcomes는 시간순."""
    if not outcomes:
        return NEW
    step = -1  # INTERVALS의 위치. 혼자 통과할 때마다 하나씩 올라가고, 실패·도움받은 통과면 처음(-1)으로
    for o in outcomes:
        step = min(step + 1, len(INTERVALS) - 1) if o.solo else -1
    retry_at = outcomes[-1].at + timedelta(days=INTERVALS[max(step, 0)])
    solo_days = {to_kst(o.at).date() for o in outcomes if o.solo}
    if len(solo_days) >= 2:
        stage = "familiar"
    elif solo_days:
        stage = "solo"
    elif any(o.passed for o in outcomes):
        stage = "assisted"
    else:
        stage = "practicing"
    return Proficiency(stage, retry_at, last_failed=not outcomes[-1].passed)


def proficiencies(session: Session) -> dict[str, Proficiency]:
    """시나리오 id → 숙련도. 실행이 없는 시나리오는 없다(new)."""
    passed_at = dict(session.execute(
        select(LabAttempt.run_id, func.min(LabAttempt.attempted_at))
        .where(LabAttempt.kind == "verify", LabAttempt.passed.is_(True)).group_by(LabAttempt.run_id)
    ).all())
    hints = dict(session.execute(select(LabHint.run_id, func.count()).group_by(LabHint.run_id)).all())
    outcomes: dict[str, list[RunOutcome]] = {}
    for run in session.scalars(select(LabRun).order_by(LabRun.started_at, LabRun.id)):
        outcome = _outcome(run, passed_at.get(run.id), hints.get(run.id, 0))
        if outcome is not None:
            outcomes.setdefault(run.scenario_id, []).append(outcome)
    return {scenario_id: proficiency(sorted(o, key=lambda x: x.at)) for scenario_id, o in outcomes.items()}


def next_lab(scenarios: list[tuple[str, list[str]]], levels: dict[str, Proficiency], weak_concepts: set[str],
             now: datetime) -> NextLab | None:
    """scenarios는 (시나리오 id, 다루는 개념 id) 목록, 파일 순서. 추천할 것이 없으면 None."""
    due = [(levels[sid].retry_at, sid) for sid, _ in scenarios
           if sid in levels and levels[sid].retry_at is not None and levels[sid].retry_at <= now]
    if due:
        return NextLab(min(due)[1], "retry", [])
    untried = [(sid, concepts) for sid, concepts in scenarios if levels.get(sid, NEW).stage == "new"]
    for sid, concepts in untried:
        weak = [c for c in concepts if c in weak_concepts]
        if weak:
            return NextLab(sid, "weak_concept", weak)
    return NextLab(untried[0][0], "new", []) if untried else None


def _outcome(run: LabRun, passed_at: datetime | None, hints: int) -> RunOutcome | None:
    if run.status == "passed" and passed_at is not None:
        return RunOutcome(at=_utc(passed_at), passed=True, solo=run.level != "easy" and hints == 0)
    if run.status in ("abandoned", "expired") and run.finished_at is not None:
        return RunOutcome(at=_utc(run.finished_at), passed=False, solo=False)
    return None  # 진행 중, 배포 실패


def _utc(value: datetime) -> datetime:
    # SQLite에서 읽은 값은 시간대가 없다. UTC로 저장했으므로 UTC로 본다
    return value if value.tzinfo else value.replace(tzinfo=UTC)
