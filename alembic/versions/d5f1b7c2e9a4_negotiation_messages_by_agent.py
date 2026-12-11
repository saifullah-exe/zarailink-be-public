"""Module 12 ZaraiAgent: negotiation_messages.by_agent

Revision ID: d5f1b7c2e9a4
Revises: c3e8a1f4d9b2
Create Date: 2026-11-28

Additive: one NOT NULL boolean with a server default, so existing rows get false and no
existing insert breaks. See .dev/modules/marketplace/zarai-agent.md.
"""
from alembic import op
import sqlalchemy as sa

revision = 'd5f1b7c2e9a4'
down_revision = 'c3e8a1f4d9b2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('negotiation_messages',
                  sa.Column('by_agent', sa.Boolean(), server_default=sa.text('false'), nullable=False))


def downgrade() -> None:
    op.drop_column('negotiation_messages', 'by_agent')
