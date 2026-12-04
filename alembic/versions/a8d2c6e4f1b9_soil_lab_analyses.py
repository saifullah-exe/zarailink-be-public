"""Module 2 soil: lab-report analyses + one active crop per plot

Revision ID: a8d2c6e4f1b9
Revises: f3b9d2a7c5e1
Create Date: 2026-12-04

Additive (plan §5, .dev/plans/module2-soil-plan.md). soil_analyses had 0 rows on the live DB (checked 2026-12-04):
- 7 nullable columns for lab-report analyses: input_type ('scan' | 'manual'), crop_type, variety, sample_date,
  lab_name, values_json (every lab value as entered), result_json (the engine output: labels, plan, rule ids).
  The old photo-era columns stay (unused); ph / ec / organic_matter_level stay filled because reels read them.
- history index (farmer_id, created_at) + plot index.
- crops: partial unique index = at most one live active crop per plot (Saif's rule, 2026-12-03). 0 plots broke it
  on the live DB (checked 2026-12-04). The API answers 409 plot_has_active_crop first; the index only stops races.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'a8d2c6e4f1b9'
down_revision = 'f3b9d2a7c5e1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('soil_analyses', sa.Column('input_type', sa.String(length=10), nullable=True))
    op.add_column('soil_analyses', sa.Column('crop_type', sa.String(length=30), nullable=True))
    op.add_column('soil_analyses', sa.Column('variety', sa.String(length=20), nullable=True))
    op.add_column('soil_analyses', sa.Column('sample_date', sa.Date(), nullable=True))
    op.add_column('soil_analyses', sa.Column('lab_name', sa.String(length=200), nullable=True))
    op.add_column('soil_analyses', sa.Column('values_json', postgresql.JSONB(), nullable=True))
    op.add_column('soil_analyses', sa.Column('result_json', postgresql.JSONB(), nullable=True))
    op.create_index('ix_soil_analyses_farmer_created', 'soil_analyses', ['farmer_id', 'created_at'])
    op.create_index('ix_soil_analyses_plot', 'soil_analyses', ['farm_plot_id'])
    op.create_index('uq_crops_one_active_per_plot', 'crops', ['farm_plot_id'], unique=True,
                    postgresql_where=sa.text("status = 'active' AND deleted_at IS NULL AND farm_plot_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_index('uq_crops_one_active_per_plot', table_name='crops')
    op.drop_index('ix_soil_analyses_plot', table_name='soil_analyses')
    op.drop_index('ix_soil_analyses_farmer_created', table_name='soil_analyses')
    for col in ('result_json', 'values_json', 'lab_name', 'sample_date', 'variety', 'crop_type', 'input_type'):
        op.drop_column('soil_analyses', col)
