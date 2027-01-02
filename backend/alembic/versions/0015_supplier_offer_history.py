"""Keep the last explicit supplier values and a private offer change/review journal."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('competitor_offers', sa.Column('last_quantity', sa.Integer()))
    op.add_column('competitor_offers', sa.Column('last_quantity_at', sa.DateTime(timezone=True)))
    op.add_column('competitor_offers', sa.Column('price_amount', sa.Numeric(20, 6)))
    op.add_column('competitor_offers', sa.Column('price_currency', sa.String(3)))
    op.add_column('competitor_offers', sa.Column('price_at', sa.DateTime(timezone=True)))
    op.add_column('competitor_offers', sa.Column('integration', sa.String(20)))
    # Existing observations are the only evidence for historical values. Do not invent a numeric price or currency.
    op.execute('UPDATE competitor_offers SET last_quantity = quantity, last_quantity_at = seen_at '
               'WHERE quantity IS NOT NULL AND quantity > 0')
    op.execute("UPDATE competitor_offers SET price_at = seen_at WHERE price IS NOT NULL AND price <> ''")
    document = sa.JSON().with_variant(postgresql.JSONB(), 'postgresql')
    op.create_table('supplier_offer_changes',
                    sa.Column('id', sa.String(36), primary_key=True),
                    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('version', sa.Integer(), nullable=False),
                    sa.Column('source', sa.String(20), nullable=False),
                    sa.Column('external_id', sa.String(100)),
                    sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('kind', sa.String(32), nullable=False),
                    sa.Column('state', sa.String(16), nullable=False),
                    sa.Column('before', document),
                    sa.Column('after', document),
                    sa.Column('details', document, nullable=False),
                    sa.Column('resolved_at', sa.DateTime(timezone=True)),
                    sa.Column('resolved_by', sa.String(250)))
    op.create_index('ix_supplier_offer_changes_source_time', 'supplier_offer_changes', ['source', 'observed_at'])
    op.create_index('ix_supplier_offer_changes_state_time', 'supplier_offer_changes', ['state', 'observed_at'])
    op.create_index('ix_supplier_offer_changes_source_external', 'supplier_offer_changes', ['source', 'external_id'])


def downgrade() -> None:
    op.drop_table('supplier_offer_changes')
    for column in ('integration', 'price_at', 'price_currency', 'price_amount', 'last_quantity_at', 'last_quantity'):
        op.drop_column('competitor_offers', column)
