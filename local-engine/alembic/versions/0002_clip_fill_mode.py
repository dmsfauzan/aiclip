"""PHASE 7: kolom clips.fill_mode (crop | blur).

Revision ID: 0002_clip_fill_mode
Revises: 0001_baseline
Create Date: 2026-12-21
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_clip_fill_mode"
down_revision: str | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.add_column(sa.Column("fill_mode", sa.String(16), nullable=False, server_default="crop"))


def downgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.drop_column("fill_mode")
