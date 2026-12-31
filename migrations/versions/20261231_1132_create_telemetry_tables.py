"""create telemetry tables

Revision ID: ec3247e0c08e
Revises: 443c7e50a11a
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ec3247e0c08e"
down_revision: str | None = "443c7e50a11a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "telemetry_events",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("schema_version", sa.SmallInteger(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("properties", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("owner_id", "event_id", name=op.f("pk_telemetry_events")),
    )
    op.create_index(
        op.f("ix_telemetry_events_owner_id_occurred_at_event_id"),
        "telemetry_events",
        ["owner_id", "occurred_at", "event_id"],
        unique=False,
    )
    op.create_table(
        "telemetry_ingest_keys",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("prefix", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telemetry_ingest_keys")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_telemetry_ingest_keys_key_hash")),
    )
    op.create_index(
        op.f("ix_telemetry_ingest_keys_owner_id"),
        "telemetry_ingest_keys",
        ["owner_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_telemetry_ingest_keys_owner_id"), table_name="telemetry_ingest_keys")
    op.drop_table("telemetry_ingest_keys")
    op.drop_index(
        op.f("ix_telemetry_events_owner_id_occurred_at_event_id"), table_name="telemetry_events"
    )
    op.drop_table("telemetry_events")
