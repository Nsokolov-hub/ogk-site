"""Preserve whether a supplier row has an unambiguous product identity."""

import sqlalchemy as sa

from alembic import op

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('competitor_offers', sa.Column('identity_confirmed', sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column('competitor_offers', 'identity_confirmed')
