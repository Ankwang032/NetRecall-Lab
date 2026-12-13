"""link answer submissions to review logs

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-13 00:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # batch(테이블 복사)를 쓰지 않는다. answer_evaluations가 이 테이블을 참조해서, 평가가 있으면
    # 옛 테이블을 지울 때 FK 검사에 걸린다. 빈 값을 허용하는 열은 ALTER TABLE ADD COLUMN으로 FK와 함께 붙일 수 있다
    # (Alembic의 add_column은 SQLite에서 FK를 붙이지 못해 SQL로 쓴다)
    op.execute(
        "ALTER TABLE answer_submissions ADD COLUMN review_log_id INTEGER"
        " CONSTRAINT fk_answer_submissions_review_log_id_review_logs REFERENCES review_logs (id)"
    )
    op.create_index(op.f('ix_answer_submissions_review_log_id'), 'answer_submissions', ['review_log_id'], unique=False)

    # 이전 기록: 같은 카드에서 답안 다음에 처음 나온 복습 기록에 연결한다 (D74)
    op.execute("""
        UPDATE answer_submissions SET review_log_id = (
            SELECT l.id FROM review_logs l JOIN questions q ON q.card_id = l.card_id
            WHERE q.id = answer_submissions.question_id AND l.reviewed_at >= answer_submissions.submitted_at
            ORDER BY l.reviewed_at, l.id LIMIT 1
        )
    """)


def downgrade() -> None:
    # 이 열은 FK가 있어 SQLite의 DROP COLUMN을 쓸 수 없고, batch(테이블 복사)는 평가가 있으면 FK 검사에 걸린다
    # (DROP TABLE은 defer_foreign_keys로도 미뤄지지 않는다). 평가가 있는 DB는 PRAGMA foreign_keys=OFF인 연결로 내린다
    op.drop_index(op.f('ix_answer_submissions_review_log_id'), table_name='answer_submissions')
    with op.batch_alter_table('answer_submissions', schema=None) as batch_op:
        batch_op.drop_column('review_log_id')
