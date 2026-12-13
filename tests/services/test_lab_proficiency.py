from datetime import UTC, datetime, timedelta

import pytest

from backend.database import init_db, make_engine, make_session_factory
from backend.models import LabAttempt, LabHint, LabRun
from backend.services.lab_proficiency import NextLab, Proficiency, RunOutcome, next_lab, proficiency, proficiencies

DAY = datetime(2026, 12, 1, 3, tzinfo=UTC)  # KST 12시


def solo(day: int) -> RunOutcome:
    return RunOutcome(at=DAY + timedelta(days=day), passed=True, solo=True)


def helped(day: int) -> RunOutcome:
    return RunOutcome(at=DAY + timedelta(days=day), passed=True, solo=False)


def failed(day: int) -> RunOutcome:
    return RunOutcome(at=DAY + timedelta(days=day), passed=False, solo=False)


def retry_in(p: Proficiency, last_day: int) -> int:
    return (p.retry_at - (DAY + timedelta(days=last_day))).days


def test_never_tried_is_new_without_retry():
    assert proficiency([]) == Proficiency("new", None)


@pytest.mark.parametrize(("outcomes", "stage"), [
    ([failed(0)], "practicing"),
    ([failed(0), helped(1)], "assisted"),
    ([helped(0), solo(1)], "solo"),
    ([solo(0), RunOutcome(at=DAY + timedelta(hours=5), passed=True, solo=True)], "solo"),  # 같은 날 두 번
    ([solo(0), failed(3), solo(9)], "familiar"),  # 서로 다른 날 혼자 두 번. 사이의 실패는 단계를 내리지 않는다
])
def test_stage(outcomes, stage):
    assert proficiency(outcomes).stage == stage


def test_solo_passes_widen_retry_7_14_30_then_stay():
    assert retry_in(proficiency([solo(0)]), 0) == 7
    assert retry_in(proficiency([solo(0), solo(7)]), 7) == 14
    assert retry_in(proficiency([solo(0), solo(7), solo(21)]), 21) == 30
    assert retry_in(proficiency([solo(0), solo(7), solo(21), solo(51)]), 51) == 30


@pytest.mark.parametrize("setback", [failed, helped])
def test_failure_or_help_restarts_at_7(setback):
    assert retry_in(proficiency([solo(0), solo(7), setback(21)]), 21) == 7
    assert retry_in(proficiency([solo(0), solo(7), setback(21), solo(28)]), 28) == 7  # 다음 혼자 통과도 7일부터


@pytest.fixture
def session(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'p.db'}")
    init_db(engine)
    with make_session_factory(engine)() as s:
        yield s
    engine.dispose()


def add_run(session, scenario_id, status, *, level="normal", passed_day=None, finished_day=None, hints=0):
    start = DAY + timedelta(days=passed_day if passed_day is not None else finished_day or 0, minutes=-30)
    run = LabRun(
        scenario_id=scenario_id, scenario_hash="h", mode="build", status=status, level=level, params_json={},
        topology_json={}, checks_json={}, goal="목표", image_digests_json={}, containerlab_version="0.83.0",
        started_at=start, expires_at=start + timedelta(hours=1),
        finished_at=DAY + timedelta(days=finished_day) if finished_day is not None else None,
    )
    session.add(run)
    session.flush()
    session.add(LabAttempt(run_id=run.id, kind="verify", passed=False, state_json={}, attempted_at=start))
    if passed_day is not None:
        session.add(LabAttempt(run_id=run.id, kind="verify", passed=True, state_json={},
                               attempted_at=DAY + timedelta(days=passed_day)))
    for step in range(hints):
        session.add(LabHint(run_id=run.id, check_id="c1", step=step + 1, shown_at=start))
    session.commit()


def test_proficiencies_from_runs(session):
    add_run(session, "LAB-001", "passed", passed_day=0, finished_day=0)
    add_run(session, "LAB-001", "passed", passed_day=5)              # 통과한 채 진행 중이어도 센다
    add_run(session, "LAB-002", "passed", passed_day=0, hints=2)     # 힌트를 봤다
    add_run(session, "LAB-003", "passed", level="easy", passed_day=0)
    add_run(session, "LAB-004", "abandoned", finished_day=2)
    add_run(session, "LAB-005", "deploy_failed")                    # 세지 않는다
    add_run(session, "LAB-005", "active")

    result = proficiencies(session)
    assert {k: v.stage for k, v in result.items()} == {
        "LAB-001": "familiar", "LAB-002": "assisted", "LAB-003": "assisted", "LAB-004": "practicing",
    }
    assert result["LAB-001"].retry_at.replace(tzinfo=UTC) == DAY + timedelta(days=5 + 14)
    assert result["LAB-004"].retry_at.replace(tzinfo=UTC) == DAY + timedelta(days=2 + 7)


@pytest.mark.parametrize(("stage", "level"), [
    ("new", "normal"), ("practicing", "easy"), ("assisted", "normal"), ("solo", "hard"), ("familiar", "hard"),
])
def test_suggested_level(stage, level):
    assert Proficiency(stage, None).suggested_level == level


@pytest.mark.parametrize(("outcomes", "level"), [
    ([solo(0), failed(1)], "normal"),             # 혼자 통과했어도 마지막이 실패면 한 단계 낮춘다
    ([helped(0), failed(1)], "easy"),
    ([failed(0), failed(1)], "easy"),             # 쉬움 아래는 없다
    ([solo(0), failed(1), helped(2)], "hard"),     # 마지막이 통과면 단계대로
])
def test_suggested_level_steps_down_after_a_failure(outcomes, level):
    assert proficiency(outcomes).suggested_level == level


SCENARIOS = [("LAB-001", ["NET-005"]), ("LAB-002", ["NET-010"]), ("LAB-003", ["NET-020", "NET-021"])]
NOW = DAY + timedelta(days=30)


def test_next_lab_prefers_the_longest_overdue_retry():
    levels = {
        "LAB-001": Proficiency("solo", NOW - timedelta(days=1)),
        "LAB-002": Proficiency("practicing", NOW - timedelta(days=3)),  # 더 오래 지났다
    }
    assert next_lab(SCENARIOS, levels, {"NET-021"}, NOW) == NextLab("LAB-002", "retry", [])


def test_next_lab_then_untried_lab_of_a_weak_concept_then_any_untried():
    levels = {"LAB-001": Proficiency("solo", NOW + timedelta(days=1))}  # 아직 때가 아니다
    assert next_lab(SCENARIOS, levels, {"NET-021", "NET-005"}, NOW) == NextLab("LAB-003", "weak_concept", ["NET-021"])
    assert next_lab(SCENARIOS, levels, set(), NOW) == NextLab("LAB-002", "new", [])


def test_no_next_lab_when_everything_is_tried_and_not_due():
    levels = {sid: Proficiency("familiar", NOW + timedelta(days=5)) for sid, _ in SCENARIOS}
    assert next_lab(SCENARIOS, levels, {"NET-005"}, NOW) is None
