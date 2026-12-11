"""Disease scans: the field (crop), the scan time, the phone's scan id, label_key, is_unsure

Revision ID: c1a7e5d3b8f2
Revises: b9e4f2c7a1d3
Create Date: 2026-12-10

Additive only: five nullable columns on disease_detections + a partial unique index on (farmer_id, client_scan_id).
Existing rows keep NULLs (label_key / is_unsure stay readable from metadata_payload; scanned_at falls back to
created_at; crop_id NULL = counts for every crop of that type, as before).
See .dev/frontend-comms/RECEIVED/08-disease-scan-field-and-date 10th dec.md.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'c1a7e5d3b8f2'
down_revision = 'b9e4f2c7a1d3'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('disease_detections', sa.Column('client_scan_id', sa.String(length=64), nullable=True))
    op.add_column('disease_detections', sa.Column('scanned_at', sa.DateTime(), nullable=True))
    op.add_column('disease_detections', sa.Column('crop_id', postgresql.UUID(as_uuid=True),
                                                  sa.ForeignKey('crops.id', ondelete='SET NULL'), nullable=True))
    op.add_column('disease_detections', sa.Column('label_key', sa.String(length=60), nullable=True))
    op.add_column('disease_detections', sa.Column('is_unsure', sa.Boolean(), nullable=True))
    op.create_index('uq_disease_farmer_client_scan', 'disease_detections', ['farmer_id', 'client_scan_id'],
                    unique=True, postgresql_where=sa.text('client_scan_id IS NOT NULL'))


def downgrade() -> None:
    op.drop_index('uq_disease_farmer_client_scan', table_name='disease_detections')
    for c in ('is_unsure', 'label_key', 'crop_id', 'scanned_at', 'client_scan_id'):
        op.drop_column('disease_detections', c)
