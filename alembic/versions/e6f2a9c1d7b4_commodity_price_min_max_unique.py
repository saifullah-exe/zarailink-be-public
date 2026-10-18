"""commodity_prices: min/max columns + one-row-per-market-per-day constraint

Revision ID: e6f2a9c1d7b4
Revises: c4e8f1a2b3d6
Create Date: 2026-10-18

Additive only. The table has never been written to by the app, so the unique constraint can't
conflict with existing rows. Needed for idempotent AMIS ingest (INSERT ... ON CONFLICT DO NOTHING).
"""
from alembic import op
import sqlalchemy as sa

revision = 'e6f2a9c1d7b4'
down_revision = 'c4e8f1a2b3d6'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('commodity_prices', sa.Column('price_min', sa.Float(), nullable=True))
    op.add_column('commodity_prices', sa.Column('price_max', sa.Float(), nullable=True))
    op.create_unique_constraint('uq_prices_crop_variety_city_day', 'commodity_prices',
                                ['crop_type', 'variety', 'city', 'recorded_at'])


def downgrade() -> None:
    op.drop_constraint('uq_prices_crop_variety_city_day', 'commodity_prices', type_='unique')
    op.drop_column('commodity_prices', 'price_max')
    op.drop_column('commodity_prices', 'price_min')
