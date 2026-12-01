"""Module 12 ZaraiAgent: zarai_agent_mandates.secondary_contact_phone

Revision ID: f3b9d2a7c5e1
Revises: d5f1b7c2e9a4
Create Date: 2026-11-30

Additive: one nullable VARCHAR(20); existing mandates keep NULL (= no second contact).
FR12.4: an unanswered agent alert is forwarded to this ZaraiLink user. See .dev/modules/marketplace/zarai-agent.md.
"""
from alembic import op
import sqlalchemy as sa

revision = 'f3b9d2a7c5e1'
down_revision = 'd5f1b7c2e9a4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('zarai_agent_mandates', sa.Column('secondary_contact_phone', sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column('zarai_agent_mandates', 'secondary_contact_phone')
