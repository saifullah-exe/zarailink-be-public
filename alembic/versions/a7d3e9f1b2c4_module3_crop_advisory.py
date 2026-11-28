"""Module 3 crop advisory: crops/crop_actions sync columns, crop_alerts, notification_log

Revision ID: a7d3e9f1b2c4
Revises: e6f2a9c1d7b4
Create Date: 2026-11-18

crops / crop_actions had 0 rows on the live DB when this was written (checked 2026-11-18), so the two
NOT NULL changes can't fail on existing data. Everything else is additive.
See .dev/docs/crop_advisory_module.md.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'a7d3e9f1b2c4'
down_revision = 'e6f2a9c1d7b4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('crops', sa.Column('area_acres', sa.Numeric(8, 2), nullable=True))
    op.add_column('crops', sa.Column('deleted_at', sa.DateTime(), nullable=True))
    op.alter_column('crops', 'sowing_date', existing_type=sa.Date(), nullable=False)
    op.create_index('ix_crops_farmer_live', 'crops', ['farmer_id'], postgresql_where=sa.text('deleted_at IS NULL'))
    op.create_index('ix_crops_status_sowing_live', 'crops', ['status', 'sowing_date'],
                    postgresql_where=sa.text('deleted_at IS NULL'))

    op.add_column('crop_actions', sa.Column('step_id', sa.Text(), nullable=True))
    op.add_column('crop_actions', sa.Column('scheduled_for', sa.Date(), nullable=True))
    op.add_column('crop_actions', sa.Column('disease', sa.Text(), nullable=True))
    op.add_column('crop_actions', sa.Column('outcome', sa.String(20), nullable=True))
    op.alter_column('crop_actions', 'completed_at', existing_type=sa.DateTime(), nullable=False)
    op.create_index('ix_crop_actions_crop_completed', 'crop_actions', ['crop_id', 'completed_at'])

    op.create_table(
        'crop_alerts',
        # (farmer_id, id): area-wide ids end in `_all`, so id alone would collide between farmers
        sa.Column('farmer_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('crop_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('crops.id', ondelete='CASCADE'), nullable=True),
        sa.Column('alert_type', sa.String(20), nullable=False),
        sa.Column('severity', sa.String(10), nullable=False),
        sa.Column('title', postgresql.JSONB(), nullable=False),
        sa.Column('message', postgresql.JSONB(), nullable=False),
        sa.Column('action', postgresql.JSONB(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column('valid_until', sa.DateTime(), nullable=True),
        sa.Column('dismissed_at', sa.DateTime(), nullable=True),
        sa.Column('pushed_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_crop_alerts_farmer_created', 'crop_alerts', ['farmer_id', 'created_at'])

    op.create_table(
        'notification_log',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('farmer_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('alert_id', sa.Text(), nullable=False),
        sa.Column('crop_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('alert_type', sa.String(20), nullable=True),
        sa.Column('severity', sa.String(10), nullable=True),
        sa.Column('title', postgresql.JSONB(), nullable=True),
        sa.Column('dismissed_at', sa.DateTime(), nullable=False),
        sa.Column('source', sa.String(10), server_default='app', nullable=False),
    )
    op.create_index('ix_notification_log_farmer_dismissed', 'notification_log', ['farmer_id', 'dismissed_at'])


def downgrade() -> None:
    op.drop_index('ix_notification_log_farmer_dismissed', table_name='notification_log')
    op.drop_table('notification_log')
    op.drop_index('ix_crop_alerts_farmer_created', table_name='crop_alerts')
    op.drop_table('crop_alerts')
    op.drop_index('ix_crop_actions_crop_completed', table_name='crop_actions')
    op.alter_column('crop_actions', 'completed_at', existing_type=sa.DateTime(), nullable=True)
    for col in ('outcome', 'disease', 'scheduled_for', 'step_id'):
        op.drop_column('crop_actions', col)
    op.drop_index('ix_crops_status_sowing_live', table_name='crops')
    op.drop_index('ix_crops_farmer_live', table_name='crops')
    op.alter_column('crops', 'sowing_date', existing_type=sa.Date(), nullable=True)
    op.drop_column('crops', 'deleted_at')
    op.drop_column('crops', 'area_acres')
