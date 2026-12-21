"""PHASE 9: audio profile, headline/watermark/progress bar, AI copy, music & brand assets, render quality & cover.

Revision ID: 0004_phase9_creator_polish
Revises: 0003_phase8_pro_editor
Create Date: 2026-12-22
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_phase9_creator_polish"
down_revision: str | None = "0003_phase8_pro_editor"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.add_column(sa.Column("audio_profile", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("headline", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("watermark", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("progress_bar", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("ai_copy", sa.JSON(), nullable=True))
    with op.batch_alter_table("render_jobs") as batch:
        batch.add_column(sa.Column("quality", sa.String(16), nullable=False, server_default="full"))
    with op.batch_alter_table("render_outputs") as batch:
        batch.add_column(sa.Column("cover_path", sa.Text(), nullable=True))
    op.create_table(
        "music_tracks",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("stored_path", sa.Text(), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "brand_assets",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="image"),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("stored_path", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.String(64), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("brand_assets")
    op.drop_table("music_tracks")
    with op.batch_alter_table("render_outputs") as batch:
        batch.drop_column("cover_path")
    with op.batch_alter_table("render_jobs") as batch:
        batch.drop_column("quality")
    with op.batch_alter_table("clips") as batch:
        batch.drop_column("ai_copy")
        batch.drop_column("progress_bar")
        batch.drop_column("watermark")
        batch.drop_column("headline")
        batch.drop_column("audio_profile")
