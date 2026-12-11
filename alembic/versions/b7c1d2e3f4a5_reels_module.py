"""reels module v1

Revision ID: b7c1d2e3f4a5
Revises: 72e6e8149f27
Create Date: 2026-10-07
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'b7c1d2e3f4a5'
down_revision = '72e6e8149f27'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- reels: new columns ---
    op.add_column('reels', sa.Column('cloudinary_public_id', sa.String(255), nullable=True))
    op.create_unique_constraint('uq_reels_cloudinary_public_id', 'reels', ['cloudinary_public_id'])
    op.add_column('reels', sa.Column('share_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('reels', sa.Column('comment_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('reels', sa.Column('rejection_reason', sa.Text(), nullable=True))
    op.add_column('reels', sa.Column('reviewed_at', sa.DateTime(), nullable=True))
    op.add_column('reels', sa.Column('reviewed_by', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key('fk_reels_reviewed_by', 'reels', 'users', ['reviewed_by'], ['id'], ondelete='SET NULL')

    # --- reels: status default + CHECK (data fix first so the constraint can apply) ---
    op.alter_column('reels', 'status', server_default='pending_review')
    op.execute("UPDATE reels SET status='pending_review' WHERE status NOT IN ('pending_review','active','rejected')")
    op.create_check_constraint('ck_reels_status', 'reels', "status IN ('pending_review','active','rejected')")
    op.create_check_constraint('ck_engagements_type', 'reel_engagements', "type IN ('like','save')")

    # --- new tables ---
    op.create_table(
        'reel_views',
        sa.Column('reel_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('max_watch_pct', sa.SmallInteger(), nullable=False),
        sa.Column('play_count', sa.Integer(), server_default='1', nullable=False),
        sa.Column('first_viewed_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.Column('last_viewed_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('max_watch_pct BETWEEN 0 AND 100', name='ck_reel_views_pct'),
        sa.ForeignKeyConstraint(['reel_id'], ['reels.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('reel_id', 'user_id'),
    )
    op.create_table(
        'contributor_follows',
        sa.Column('follower_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('contributor_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('follower_id <> contributor_id', name='ck_follows_not_self'),
        sa.ForeignKeyConstraint(['follower_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['contributor_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('follower_id', 'contributor_id'),
    )

    # --- indexes ---
    op.create_index('idx_reels_status_created', 'reels', ['status', sa.text('created_at DESC'), sa.text('id DESC')])
    op.create_index('idx_reels_contributor_created', 'reels', ['contributor_id', sa.text('created_at DESC'), sa.text('id DESC')])
    op.create_index('idx_reels_crop_tags', 'reels', ['crop_tags'], postgresql_using='gin')
    op.create_index('idx_reels_topic_tags', 'reels', ['topic_tags'], postgresql_using='gin')
    op.create_index('idx_engagements_user_type_created', 'reel_engagements', ['user_id', 'type', sa.text('created_at DESC')])
    op.create_index('idx_reel_comments_reel_created', 'reel_comments', ['reel_id', sa.text('created_at DESC')],
                    postgresql_where=sa.text('parent_comment_id IS NULL'))
    op.create_index('idx_reel_comments_parent_created', 'reel_comments', ['parent_comment_id', 'created_at'],
                    postgresql_where=sa.text('parent_comment_id IS NOT NULL'))
    op.create_index('idx_reel_views_user', 'reel_views', ['user_id'])
    op.create_index('idx_follows_contributor', 'contributor_follows', ['contributor_id'])


def downgrade() -> None:
    op.drop_index('idx_follows_contributor', table_name='contributor_follows')
    op.drop_index('idx_reel_views_user', table_name='reel_views')
    op.drop_index('idx_reel_comments_parent_created', table_name='reel_comments')
    op.drop_index('idx_reel_comments_reel_created', table_name='reel_comments')
    op.drop_index('idx_engagements_user_type_created', table_name='reel_engagements')
    op.drop_index('idx_reels_topic_tags', table_name='reels')
    op.drop_index('idx_reels_crop_tags', table_name='reels')
    op.drop_index('idx_reels_contributor_created', table_name='reels')
    op.drop_index('idx_reels_status_created', table_name='reels')
    op.drop_table('contributor_follows')
    op.drop_table('reel_views')
    op.drop_constraint('ck_engagements_type', 'reel_engagements', type_='check')
    op.drop_constraint('ck_reels_status', 'reels', type_='check')
    op.alter_column('reels', 'status', server_default='processing')
    op.drop_constraint('fk_reels_reviewed_by', 'reels', type_='foreignkey')
    op.drop_column('reels', 'reviewed_by')
    op.drop_column('reels', 'reviewed_at')
    op.drop_column('reels', 'rejection_reason')
    op.drop_column('reels', 'comment_count')
    op.drop_column('reels', 'share_count')
    op.drop_constraint('uq_reels_cloudinary_public_id', 'reels', type_='unique')
    op.drop_column('reels', 'cloudinary_public_id')
