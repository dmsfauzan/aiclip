"""PHASE 8: word timestamps, caption modes/templates, preview render + render stats.

Revision ID: 0003_phase8_pro_editor
Revises: 0002_clip_fill_mode
Create Date: 2026-12-21
"""
from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision: str = "0003_phase8_pro_editor"
down_revision: str | None = "0002_clip_fill_mode"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BASE_STYLE = {
    "font_family": "Arial", "font_size": 56, "bold": True, "uppercase": False,
    "text_color": "#FFFFFF", "highlight_color": "#FFE600", "outline_color": "#000000", "outline_width": 3,
    "background_color": "#000000", "background_opacity": 0.0, "position": "bottom", "margin_v": 10,
}

BUILTIN_TEMPLATES = [
    ("Classic White", "normal", {}),
    ("Bold Yellow", "word_highlight", {"font_family": "Impact", "font_size": 64, "uppercase": True, "text_color": "#FFFFFF", "highlight_color": "#FFE600", "outline_width": 5}),
    ("Karaoke Neon", "karaoke", {"font_family": "Impact", "font_size": 62, "uppercase": True, "text_color": "#FFFFFF", "highlight_color": "#00E5FF", "outline_width": 4}),
    ("Minimal Center", "normal", {"font_family": "Segoe UI", "font_size": 46, "position": "middle", "outline_width": 2, "background_opacity": 0.35}),
    ("Podcast Highlight", "word_highlight", {"font_family": "Verdana", "font_size": 54, "text_color": "#FFFFFF", "highlight_color": "#7CFC00", "background_opacity": 0.45, "position": "bottom"}),
    ("News Caption", "normal", {"font_family": "Tahoma", "font_size": 48, "bold": True, "uppercase": False, "background_color": "#001B44", "background_opacity": 0.85, "outline_width": 1, "position": "bottom", "margin_v": 6}),
]


def upgrade() -> None:
    op.create_table(
        "transcript_words",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("transcript_segment_id", sa.String(32), sa.ForeignKey("transcript_segments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("word_index", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.Float(), nullable=False),
        sa.Column("end_time", sa.Float(), nullable=False),
        sa.Column("word", sa.String(128), nullable=False),
        sa.Column("probability", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_transcript_words_transcript_segment_id", "transcript_words", ["transcript_segment_id"])
    op.create_table(
        "clip_caption_words",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("clip_caption_id", sa.String(32), sa.ForeignKey("clip_captions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("word_index", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.Float(), nullable=False),
        sa.Column("end_time", sa.Float(), nullable=False),
        sa.Column("word", sa.String(128), nullable=False),
        sa.Column("highlight_group", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_clip_caption_words_clip_caption_id", "clip_caption_words", ["clip_caption_id"])
    op.create_table(
        "caption_templates",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("style_json", sa.JSON(), nullable=False),
        sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    with op.batch_alter_table("clips") as batch:
        batch.add_column(sa.Column("caption_mode", sa.String(24), nullable=False, server_default="normal"))
        batch.add_column(sa.Column("caption_template_id", sa.String(32), nullable=True))
    with op.batch_alter_table("render_jobs") as batch:
        batch.add_column(sa.Column("render_speed", sa.Float(), nullable=True))
        batch.add_column(sa.Column("estimated_seconds", sa.Float(), nullable=True))
        batch.add_column(sa.Column("estimated_output_bytes", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("preview_only", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("preview_expires_at", sa.DateTime(timezone=True), nullable=True))

    templates = sa.table(
        "caption_templates",
        sa.column("id", sa.String),
        sa.column("name", sa.String),
        sa.column("mode", sa.String),
        sa.column("style_json", sa.JSON),
        sa.column("is_builtin", sa.Boolean),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(timezone.utc)
    op.bulk_insert(templates, [
        {"id": uuid.uuid4().hex, "name": name, "mode": mode, "style_json": {**BASE_STYLE, **overrides}, "is_builtin": True, "created_at": now, "updated_at": now}
        for name, mode, overrides in BUILTIN_TEMPLATES
    ])


def downgrade() -> None:
    with op.batch_alter_table("render_jobs") as batch:
        batch.drop_column("preview_expires_at")
        batch.drop_column("preview_only")
        batch.drop_column("estimated_output_bytes")
        batch.drop_column("estimated_seconds")
        batch.drop_column("render_speed")
    with op.batch_alter_table("clips") as batch:
        batch.drop_column("caption_template_id")
        batch.drop_column("caption_mode")
    op.drop_table("caption_templates")
    op.drop_table("clip_caption_words")
    op.drop_table("transcript_words")
