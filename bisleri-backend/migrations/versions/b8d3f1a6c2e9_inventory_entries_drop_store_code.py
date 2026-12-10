"""inventory_entries: no Blinkit store on a stock line (warehouse level only)

Revision ID: b8d3f1a6c2e9
Revises: f7b2d9c4a1e8
Create Date: 2026-12-10 00:00:00.000000

After the Blinkit showcase (9-10 Dec 2026) stock is entered and viewed only per BIPL warehouse:

  inventory_entries.store_code            dropped (with its link to blinkit_store_master and the
                                          index ix_inventory_entries_store_date). Only test lines
                                          existed; they stay, without a store.
  ix_inventory_entries_date_wh_sku        new index (inv_date, warehouse_code, sku_code) for the
                                          daily totals per warehouse and SKU. NOT unique: the same
                                          SKU can be added several times a day, each a separate row.

blinkit_store_master, warehouse_store_mapping and inventory_viewer_stores are kept exactly as they
are; nothing reads them any more. inventory_operator_warehouses is unchanged (one or more
warehouses per Bisleri user). Downgrade adds an empty, optional store_code column again (the old
store values cannot be restored).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b8d3f1a6c2e9'
down_revision: Union[str, None] = 'f7b2d9c4a1e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_inventory_entries_store_date")
    op.execute("ALTER TABLE inventory_entries DROP COLUMN IF EXISTS store_code")
    op.execute("CREATE INDEX IF NOT EXISTS ix_inventory_entries_date_wh_sku "
               "ON inventory_entries (inv_date, warehouse_code, sku_code)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_inventory_entries_date_wh_sku")
    op.add_column('inventory_entries', sa.Column('store_code', sa.String(50), nullable=True))
    op.create_foreign_key('inventory_entries_store_code_fkey', 'inventory_entries', 'blinkit_store_master',
                          ['store_code'], ['store_code'])
    op.create_index('ix_inventory_entries_store_date', 'inventory_entries', ['store_code', 'inv_date'])
