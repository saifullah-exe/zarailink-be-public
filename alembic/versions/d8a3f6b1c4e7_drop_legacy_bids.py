"""Drop the legacy bids table and deals.winning_bid_id

Revision ID: d8a3f6b1c4e7
Revises: c1a7e5d3b8f2
Create Date: 2026-12-11

Bids were the pre-negotiation marketplace; nothing has written to them since negotiation threads replaced
them. On 2026-12-11 the live table had 0 rows and no deal had a winning_bid_id. Deploy the code without the
Bid model first, then run this.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'd8a3f6b1c4e7'
down_revision = 'c1a7e5d3b8f2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column('deals', 'winning_bid_id')  # also drops deals_winning_bid_id_fkey
    op.drop_table('bids')


def downgrade() -> None:
    op.create_table(
        'bids',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('listing_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('listings.id', ondelete='CASCADE')),
        sa.Column('buyer_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id')),
        sa.Column('round_number', sa.Integer(), server_default='1'),
        sa.Column('buyer_offer_price', sa.Float()),
        sa.Column('agent_counter_price', sa.Float(), nullable=True),
        sa.Column('status', sa.String(length=30), server_default='pending'),
        sa.Column('buyer_message', sa.Text(), nullable=True),
        sa.Column('agent_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
    )
    op.add_column('deals', sa.Column('winning_bid_id', postgresql.UUID(as_uuid=True),
                                     sa.ForeignKey('bids.id', name='deals_winning_bid_id_fkey'), nullable=True))
