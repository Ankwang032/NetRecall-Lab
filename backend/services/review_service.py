"""FSRS 복습 흐름: 복습할 카드 조회와 평가 반영."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import AnswerSubmission, Concept, Question, ReviewCard, ReviewLog
from integrations import fsrs


class CardNotFound(LookupError):
    pass


class CardNotReviewable(ValueError):
    """질문이 사라졌거나(비활성) 개념이 보관된 카드."""


class SubmissionNotLinkable(ValueError):
    """없거나, 다른 카드의 답안이거나, 이미 다른 복습 기록에 연결된 답안."""


def due_cards(session: Session, now: datetime) -> list[tuple[ReviewCard, Concept]]:
    """지금 복습할 카드. 기한이 오래된 것부터. 한 번도 학습하지 않은 새 카드는 넣지 않는다(new_cards, D72)."""
    rows = session.execute(
        select(ReviewCard, Concept)
        .join(Concept, ReviewCard.concept_id == Concept.id)
        .where(ReviewCard.active.is_(True), Concept.archived.is_(False), ReviewCard.due_at <= now)
        .order_by(ReviewCard.due_at, ReviewCard.id)
    )
    return [(card, concept) for card, concept in rows if not fsrs.is_new(card.card_json)]


def new_cards(session: Session) -> list[tuple[ReviewCard, Concept]]:
    """한 번도 학습하지 않은 카드. 따로 시작한다. 한 번 평가하면 복습할 카드로 넘어간다. 추가된 순서."""
    rows = session.execute(
        select(ReviewCard, Concept)
        .join(Concept, ReviewCard.concept_id == Concept.id)
        .where(ReviewCard.active.is_(True), Concept.archived.is_(False))
        .order_by(ReviewCard.id)
    )
    return [(card, concept) for card, concept in rows if fsrs.is_new(card.card_json)]


def submit_review(
    session: Session, card_id: int, rating: int, now: datetime, submission_ids: Sequence[int] = (),
) -> ReviewLog:
    """평가를 반영하고 복습 기록을 남긴다. 등급을 고르며 본 답안(submission_ids)을 이 기록에 연결한다.

    카드 갱신, 기록 추가, 답안 연결은 한 트랜잭션이다.
    """
    try:
        card = session.get(ReviewCard, card_id)
        if card is None:
            raise CardNotFound(card_id)
        if not card.active or session.get_one(Concept, card.concept_id).archived:
            raise CardNotReviewable(card_id)
        submissions = _linkable_submissions(session, card_id, submission_ids)

        result = fsrs.review(card.card_json, rating, now)
        card.card_json = result.card_json
        card.due_at = result.due_at
        card.updated_at = now
        log = ReviewLog(
            card_id=card.id, rating=rating, reviewed_at=now,
            next_due_at=result.due_at, log_json=result.log_json,
        )
        session.add(log)
        session.flush()
        for submission in submissions:
            submission.review_log_id = log.id
        session.commit()
    except Exception:
        session.rollback()
        raise
    return log


def _linkable_submissions(session: Session, card_id: int, submission_ids: Sequence[int]) -> list[AnswerSubmission]:
    submissions = []
    for submission_id in dict.fromkeys(submission_ids):  # 같은 id가 두 번 와도 한 번만
        submission = session.get(AnswerSubmission, submission_id)
        if (submission is None or submission.review_log_id is not None
                or session.get_one(Question, submission.question_id).card_id != card_id):
            raise SubmissionNotLinkable(submission_id)
        submissions.append(submission)
    return submissions
