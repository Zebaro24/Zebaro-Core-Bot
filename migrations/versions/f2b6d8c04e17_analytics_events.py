"""analytics events

Revision ID: f2b6d8c04e17
Revises: e5f1a9c3b7d2
Create Date: 2026-12-22 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.sql import Json


revision: str = 'f2b6d8c04e17'
down_revision: str | None = 'e5f1a9c3b7d2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('analytics_events',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('at', sa.BigInteger(), nullable=False),
    sa.Column('day', sa.String(length=10), nullable=False),
    sa.Column('service', sa.String(length=40), nullable=False),
    sa.Column('event', sa.String(length=40), nullable=False),
    sa.Column('path', sa.String(length=300), nullable=True),
    sa.Column('source', sa.String(length=255), nullable=True),
    sa.Column('ref', sa.String(length=64), nullable=True),
    sa.Column('utm', Json(), nullable=True),
    sa.Column('country', sa.String(length=2), nullable=True),
    sa.Column('device', sa.String(length=10), nullable=True),
    sa.Column('browser', sa.String(length=20), nullable=True),
    sa.Column('lang', sa.String(length=3), nullable=True),
    sa.Column('props', Json(), nullable=True),
    sa.Column('visitor', sa.String(length=16), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('analytics_events', schema=None) as batch_op:
        batch_op.create_index('ix_analytics_events_day', ['day', 'service'], unique=False)
        batch_op.create_index('ix_analytics_events_event', ['service', 'event', 'day'], unique=False)
        batch_op.create_index('ix_analytics_events_visitor', ['day', 'visitor'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('analytics_events', schema=None) as batch_op:
        batch_op.drop_index('ix_analytics_events_visitor')
        batch_op.drop_index('ix_analytics_events_event')
        batch_op.drop_index('ix_analytics_events_day')

    op.drop_table('analytics_events')
