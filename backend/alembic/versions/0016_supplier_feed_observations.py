"""Preserve current raw and normalized product data from authorized supplier feeds."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    document = sa.JSON().with_variant(postgresql.JSONB(), 'postgresql')
    op.create_table('supplier_feed_observations',
                    sa.Column('id', sa.String(36), primary_key=True),
                    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('version', sa.Integer(), nullable=False),
                    sa.Column('source', sa.String(20), nullable=False),
                    sa.Column('external_id', sa.String(100), nullable=False),
                    sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('raw', document, nullable=False),
                    sa.Column('normalized', document, nullable=False),
                    sa.UniqueConstraint('source', 'external_id'))
    op.create_index('ix_supplier_feed_observations_source_time', 'supplier_feed_observations',
                    ['source', 'observed_at'])


def downgrade() -> None:
    op.drop_table('supplier_feed_observations')
