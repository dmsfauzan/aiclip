"""PHASE 10: persistent job history + caption translation storage.

Revision ID: 0005_job_history_translation
Revises: 0004_phase9_creator_polish
Create Date: 2026-12-26
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_job_history_translation"
down_revision: str | None = "0004_phase9_creator_polish"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_history",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("job_type", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("progress", sa.Float(), nullable=False, server_default="0"),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error", sa.JSON(), nullable=True),
        sa.Column("meta", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_job_history_job_type", "job_history", ["job_type"])
    op.create_index("ix_job_history_updated_at", "job_history", ["updated_at"])
    with op.batch_alter_table("clips") as batch:
        batch.add_column(sa.Column("caption_translation", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.drop_column("caption_translation")
    op.drop_index("ix_job_history_updated_at", table_name="job_history")
    op.drop_index("ix_job_history_job_type", table_name="job_history")
    op.drop_table("job_history")
