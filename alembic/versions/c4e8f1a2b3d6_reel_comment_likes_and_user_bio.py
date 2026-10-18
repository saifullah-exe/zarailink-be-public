"""reel comment likes + user bio

Revision ID: c4e8f1a2b3d6
Revises: b7c1d2e3f4a5
Create Date: 2026-10-17

Additive only: one new table, one new nullable column. Approved by Saif 2026-10-17.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'c4e8f1a2b3d6'
down_revision = 'b7c1d2e3f4a5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # One row per (comment, liker); reel_comments.like_count (already exists) is the cached counter.
    op.create_table(
        'reel_comment_likes',
        sa.Column('comment_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('reel_comments.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
    )
    # Contributor bio (SDS 9.3). Length is enforced in the API schema (max 500).
    op.add_column('users', sa.Column('bio', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'bio')
    op.drop_table('reel_comment_likes')
