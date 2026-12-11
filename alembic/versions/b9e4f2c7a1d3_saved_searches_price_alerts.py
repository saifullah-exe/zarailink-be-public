"""Buyer saved searches + price alerts

Revision ID: b9e4f2c7a1d3
Revises: a8d2c6e4f1b9
Create Date: 2026-12-06

Additive only: two new tables. negotiation_offers.status is a plain VARCHAR(20) (no CHECK), so the new
'expired' offer status (48 h without an answer, SDS FR5.4) needs no schema change.
See .dev/modules/marketplace/saved-searches-and-price-alerts.md.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'b9e4f2c7a1d3'
down_revision = 'a8d2c6e4f1b9'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'saved_searches',
        sa.Column('id', postgresql.UUID(as_uuid=True), server_default=sa.text('gen_random_uuid()'), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('crop_type', sa.String(100), nullable=False),
        sa.Column('district', sa.String(100), nullable=True),
        sa.Column('max_price_pkr', sa.Float(), nullable=True),
        sa.Column('min_quantity_maund', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_saved_searches_user_id', 'saved_searches', ['user_id'])
    op.create_table(
        'price_alerts',
        sa.Column('id', postgresql.UUID(as_uuid=True), server_default=sa.text('gen_random_uuid()'), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('crop_type', sa.String(100), nullable=False),
        sa.Column('district', sa.String(100), nullable=True),
        sa.Column('direction', sa.String(10), nullable=False),
        sa.Column('target_price_pkr', sa.Float(), nullable=False),
        sa.Column('triggered_on', sa.Date(), nullable=True),
        sa.Column('triggered_price_pkr', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("direction IN ('above','below')", name='ck_price_alerts_direction'),
    )
    op.create_index('ix_price_alerts_user_id', 'price_alerts', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_price_alerts_user_id', table_name='price_alerts')
    op.drop_table('price_alerts')
    op.drop_index('ix_saved_searches_user_id', table_name='saved_searches')
    op.drop_table('saved_searches')
