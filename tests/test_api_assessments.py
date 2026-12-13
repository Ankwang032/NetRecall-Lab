from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.main import create_app
from backend.models import LLMCall
from backend.services import ai_prompts as prompts
from integrations.llm import LLMError
from tests.fakes import FakeLLM

SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "concepts"

VARIANT = prompts.VariantQuestion(question="변형 질문")
DIFFICULTY = prompts.DifficultyAssessment(reason="비슷하다", relative_difficulty=0)
EVALUATION = prompts.AnswerEvaluation(
    score=75, accuracy=80, completeness=70, logic=75, technical_validity=80, application=65,
    strengths=["핵심을 짚음"], missing_points=["왕복 경로 누락"], technical_errors=[],
    recommended_lab="LAB-002",
)


def client_with(tmp_path, *responses):
    llm = FakeLLM(*responses)
    app = create_app(f"sqlite:///{tmp_path / 'api.db'}", SAMPLES, llm=llm)
    client = TestClient(app)
    client.post("/sync/markdown")
    return client


def static_routing_card(client):
    return next(c["card_id"] for c in client.get("/reviews/new").json() if c["concept_id"] == "NET-010")


def test_full_learning_cycle(tmp_path):
    client = client_with(tmp_path, VARIANT, DIFFICULTY, EVALUATION)
    card_id = static_routing_card(client)

    res = client.post(f"/cards/{card_id}/questions")
    assert res.status_code == 201
    q = res.json()
    assert (q["card_id"], q["concept_id"], q["question"]) == (card_id, "NET-010", "변형 질문")
    assert (q["relative_difficulty"], q["difficulty_reason"]) == (0, "비슷하다")
    assert q["created_at"].endswith("+09:00")

    res = client.post(f"/questions/{q['question_id']}/answers", json={"answer": "다음 홉을 지정한다"})
    assert res.status_code == 201
    ev = res.json()
    assert (ev["score"], ev["application"], ev["recommended_lab"]) == (75, 65, "LAB-002")
    assert ev["missing_points"] == ["왕복 경로 누락"]
    assert ev["model"] == "fake-model" and ev["submitted_at"].endswith("+09:00")

    # 피드백을 본 뒤 등급은 사용자가 고른다
    assert client.post("/reviews", json={"card_id": card_id, "rating": 2}).status_code == 200


def test_original_then_variant_cycle(tmp_path):
    client = client_with(tmp_path, EVALUATION, VARIANT, DIFFICULTY, EVALUATION)
    card_id = static_routing_card(client)

    res = client.post(f"/cards/{card_id}/questions/original")
    assert res.status_code == 201
    original = res.json()
    assert original["kind"] == "original" and original["question"] == original["base_question"]
    assert (original["relative_difficulty"], original["difficulty_reason"]) == (None, None)
    res = client.post(f"/questions/{original['question_id']}/answers", json={"answer": "1차 답안"})
    assert res.status_code == 201

    # 필요하면 2차로 변형 질문을 받는다
    variant = client.post(f"/cards/{card_id}/questions").json()
    assert (variant["kind"], variant["question"]) == ("variant", "변형 질문")
    res = client.post(f"/questions/{variant['question_id']}/answers", json={"answer": "2차 답안"})
    assert res.status_code == 201
    assert client.post("/reviews", json={"card_id": card_id, "rating": 3}).status_code == 200


def test_original_question_works_without_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    client = TestClient(create_app(f"sqlite:///{tmp_path / 'api.db'}", SAMPLES))
    client.post("/sync/markdown")
    card_id = client.get("/reviews/new").json()[0]["card_id"]
    assert client.post(f"/cards/{card_id}/questions/original").status_code == 201
    assert client.post("/cards/999/questions/original").status_code == 404


def test_ai_endpoints_are_503_without_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    client = TestClient(create_app(f"sqlite:///{tmp_path / 'api.db'}", SAMPLES))
    client.post("/sync/markdown")
    card_id = client.get("/reviews/new").json()[0]["card_id"]
    assert client.post(f"/cards/{card_id}/questions").status_code == 503
    assert client.post("/questions/1/answers", json={"answer": "답"}).status_code == 503
    assert client.get("/reviews/due").status_code == 200  # 나머지 기능은 동작한다


def test_llm_failure_is_502(tmp_path):
    client = client_with(tmp_path, LLMError("할당량 초과"))
    res = client.post(f"/cards/{static_routing_card(client)}/questions")
    assert res.status_code == 502 and "할당량 초과" in res.json()["detail"]


def test_answer_llm_failure_is_502(tmp_path):
    client = client_with(tmp_path, VARIANT, DIFFICULTY, LLMError("시간 초과"))
    q = client.post(f"/cards/{static_routing_card(client)}/questions").json()
    assert client.post(f"/questions/{q['question_id']}/answers", json={"answer": "답"}).status_code == 502


def test_unknown_card_and_question_are_404(tmp_path):
    client = client_with(tmp_path)
    assert client.post("/cards/999/questions").status_code == 404
    assert client.post("/questions/999/answers", json={"answer": "답"}).status_code == 404


@pytest.mark.parametrize("answer", ["", "가" * 10_001])
def test_answer_length_is_validated(tmp_path, answer):
    client = client_with(tmp_path)
    assert client.post("/questions/1/answers", json={"answer": answer}).status_code == 422


def test_ai_calls_are_recorded_and_limited(tmp_path):
    llm = FakeLLM(VARIANT, DIFFICULTY, EVALUATION)
    app = create_app(f"sqlite:///{tmp_path / 'api.db'}", SAMPLES, llm=llm, llm_daily_limit=3)
    client = TestClient(app)
    client.post("/sync/markdown")
    card_id = static_routing_card(client)
    q = client.post(f"/cards/{card_id}/questions").json()
    assert client.post(f"/questions/{q['question_id']}/answers", json={"answer": "답"}).status_code == 201
    with app.state.session_factory() as session:
        recorded = [(c.purpose, c.prompt_version, c.status) for c in session.scalars(select(LLMCall).order_by(LLMCall.id))]
    assert recorded == [(p, prompts.PROMPT_VERSION, "ok") for p in ("variant", "difficulty", "evaluate")]

    usage = client.get("/llm/usage").json()
    assert usage["limit"] == 3
    assert {k: usage["today"][k] for k in ("calls", "input_tokens", "output_tokens")} == {
        "calls": 3, "input_tokens": 300, "output_tokens": 60}
    assert len(usage["days"]) == 7 and usage["days"][-1] == usage["today"]
    assert client.get("/dashboard/summary").json()["llm"] == usage

    res = client.post(f"/questions/{q['question_id']}/answers", json={"answer": "다시"})
    assert (res.status_code, res.json()["detail"]) == (429, "오늘 AI 호출 한도(3회)를 다 썼습니다. 한국 시간 자정에 초기화됩니다.")
    assert len(llm.calls) == 3  # 상한에 닿은 요청은 LLM을 부르지 않는다
    assert client.get("/reviews/due").status_code == 200  # 나머지 기능은 동작한다


def test_failed_ai_call_is_recorded(tmp_path):
    client = client_with(tmp_path, LLMError("응답 없음"))
    res = client.post(f"/cards/{static_routing_card(client)}/questions")
    assert res.status_code == 502
    assert client.get("/llm/usage").json()["today"]["calls"] == 1  # 저장된 질문은 없어도 호출은 남는다


def test_usage_is_readable_without_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("NETRECALL_LLM_DAILY_LIMIT", "40")
    client = TestClient(create_app(f"sqlite:///{tmp_path / 'api.db'}", SAMPLES))
    usage = client.get("/llm/usage").json()
    assert (usage["limit"], usage["today"]["calls"]) == (40, 0)


def test_review_links_answers_shown_while_rating(tmp_path):
    client = client_with(tmp_path, EVALUATION, VARIANT, DIFFICULTY, EVALUATION)
    card_id = static_routing_card(client)
    original = client.post(f"/cards/{card_id}/questions/original").json()
    first = client.post(f"/questions/{original['question_id']}/answers", json={"answer": "1차"}).json()
    variant = client.post(f"/cards/{card_id}/questions").json()
    second = client.post(f"/questions/{variant['question_id']}/answers", json={"answer": "2차"}).json()

    res = client.post("/reviews", json={"card_id": card_id, "rating": 2,
                                        "submission_ids": [first["submission_id"], second["submission_id"]]})
    assert res.status_code == 200

    card = next(c for c in client.get("/concepts/NET-010/history").json()["cards"] if c["card_id"] == card_id)
    assert [(h["rating"], h["scores"]) for h in card["history"]] == [
        (2, [{"kind": "original", "score": 75}, {"kind": "variant", "score": 75}]),
    ]
    assert card["history"][0]["reviewed_at"].endswith("+09:00")

    # 답안 없이 고른 등급도 기록에 남는다. 최근 것부터
    client.post("/reviews", json={"card_id": card_id, "rating": 4})
    card = next(c for c in client.get("/concepts/NET-010/history").json()["cards"] if c["card_id"] == card_id)
    assert [(h["rating"], len(h["scores"])) for h in card["history"]] == [(4, 0), (2, 2)]


def test_review_rejects_answers_it_cannot_link(tmp_path):
    client = client_with(tmp_path, EVALUATION)
    cards = [c["card_id"] for c in client.get("/reviews/new").json() if c["concept_id"] == "NET-010"]
    question = client.post(f"/cards/{cards[0]}/questions/original").json()
    submission_id = client.post(f"/questions/{question['question_id']}/answers", json={"answer": "답"}).json()["submission_id"]

    for card_id, ids in [(cards[1], [submission_id]), (cards[0], [999])]:  # 다른 카드의 답안, 없는 답안
        res = client.post("/reviews", json={"card_id": card_id, "rating": 3, "submission_ids": ids})
        assert res.status_code == 409
    # 거절되면 등급도 저장하지 않는다
    assert {c["card_id"] for c in client.get("/reviews/new").json()} >= set(cards[:2])

    assert client.post("/reviews", json={"card_id": cards[0], "rating": 3, "submission_ids": [submission_id]}).status_code == 200
    res = client.post("/reviews", json={"card_id": cards[0], "rating": 3, "submission_ids": [submission_id]})
    assert res.status_code == 409  # 이미 연결된 답안
