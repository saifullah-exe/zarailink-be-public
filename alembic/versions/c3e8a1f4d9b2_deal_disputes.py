"""Module 9: deal_disputes (flag a deal as unfulfilled, FR9.4)

Revision ID: c3e8a1f4d9b2
Revises: a7d3e9f1b2c4
Create Date: 2026-11-28

Additive only: one new table. deals.status is a plain VARCHAR(30) (no CHECK), so the new
'disputed' value needs no schema change. See .dev/modules/marketplace/disputes-and-reliability.md.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'c3e8a1f4d9b2'
down_revision = 'a7d3e9f1b2c4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'deal_disputes',
        sa.Column('id', postgresql.UUID(as_uuid=True), server_default=sa.text('gen_random_uuid()'), primary_key=True),
        sa.Column('deal_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('deals.id', ondelete='CASCADE'), nullable=False),
        sa.Column('raised_by_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('against_user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('reason', sa.String(30), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('previous_status', sa.String(30), nullable=False),
        sa.Column('status', sa.String(20), server_default='open', nullable=False),
        sa.Column('resolution_note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.Column('resolved_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('deal_id', name='uq_deal_disputes_deal_id'),  # FR9.4: a deal can be flagged once
        sa.CheckConstraint("status IN ('open','upheld','dismissed')", name='ck_deal_disputes_status'),
        sa.CheckConstraint("reason IN ('not_delivered','not_picked_up','not_paid','quality','other')",
                           name='ck_deal_disputes_reason'),
    )
    op.create_index('ix_deal_disputes_against_user_id', 'deal_disputes', ['against_user_id'])


def downgrade() -> None:
    op.drop_index('ix_deal_disputes_against_user_id', table_name='deal_disputes')
    op.drop_table('deal_disputes')
