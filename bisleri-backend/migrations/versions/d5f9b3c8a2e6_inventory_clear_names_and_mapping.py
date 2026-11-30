"""Inventory Portal: clearer table names + warehouse/store mapping

Revision ID: d5f9b3c8a2e6
Revises: c4e8a1f7d2b9
Create Date: 2026-11-30 00:00:00.000000

So that anyone reading the database understands the names (30 Nov 2026):

  blinkit_stores                -> blinkit_store_master
  inventory_batches             -> inventory_submissions   (one row per Submit All)
  inventory_user_warehouses     -> inventory_operator_warehouses
  inventory_viewer_store        -> inventory_viewer_stores
  inventory_entries.batch_id    -> submission_id
  inventory_entries.batch_no    -> product_batch_no        (the product's batch)
  inventory_operator_stores     -> dropped (the stores of an operator now follow
                                   from the warehouse/store mapping)
  warehouse_store_mapping       -> new: which warehouse serves which Blinkit store
                                   (many-to-many)

Existing rows are kept (tables are renamed, not rebuilt). The mapping starts empty:
load the client's Excel with
  python scripts/load_inventory_masters.py --mapping Warehouse_Store_Mapping.xlsx
or add the pairs in User Management > Warehouse & Stores. Until a warehouse has
stores mapped, operators cannot enter stock for it.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'd5f9b3c8a2e6'
down_revision: Union[str, None] = 'c4e8a1f7d2b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (old, new) — also renames the primary-key index and the id sequence so the
# database objects carry the new names too. IF EXISTS: harmless when absent.
TABLE_RENAMES = [
    ('blinkit_stores', 'blinkit_store_master'),
    ('inventory_batches', 'inventory_submissions'),
    ('inventory_user_warehouses', 'inventory_operator_warehouses'),
    ('inventory_viewer_store', 'inventory_viewer_stores'),
]
INDEX_RENAMES = [
    ('uq_blinkit_stores_store_code', 'uq_blinkit_store_master_store_code'),
    ('ix_inventory_entries_batch_id', 'ix_inventory_entries_submission_id'),
    ('ix_inventory_viewer_store_store_code', 'ix_inventory_viewer_stores_store_code'),
]


def _rename_table(old: str, new: str) -> None:
    op.execute(f"ALTER TABLE {old} RENAME TO {new}")
    op.execute(f"ALTER INDEX IF EXISTS {old}_pkey RENAME TO {new}_pkey")
    op.execute(f"ALTER SEQUENCE IF EXISTS {old}_id_seq RENAME TO {new}_id_seq")


def upgrade() -> None:
    for old, new in TABLE_RENAMES:
        _rename_table(old, new)
    for old, new in INDEX_RENAMES:
        op.execute(f"ALTER INDEX IF EXISTS {old} RENAME TO {new}")
    op.alter_column('inventory_entries', 'batch_id', new_column_name='submission_id')
    op.alter_column('inventory_entries', 'batch_no', new_column_name='product_batch_no')

    # The operator's stores now come from the mapping; viewers no longer have warehouses.
    op.execute("DROP TABLE IF EXISTS inventory_operator_stores")
    op.execute("DROP TABLE IF EXISTS inventory_operator_viewers")
    op.execute("DELETE FROM inventory_operator_warehouses "
               "WHERE username IN (SELECT username FROM inventory_viewer_stores)")

    op.create_table(
        'warehouse_store_mapping',
        sa.Column('warehouse_code', sa.String(50), sa.ForeignKey('location_master.warehouse_code'), primary_key=True),
        sa.Column('store_code', sa.String(50), sa.ForeignKey('blinkit_store_master.store_code'), primary_key=True),
        sa.Column('created_by', sa.String(50), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index('ix_warehouse_store_mapping_store_code', 'warehouse_store_mapping', ['store_code'])


def downgrade() -> None:
    op.drop_index('ix_warehouse_store_mapping_store_code', table_name='warehouse_store_mapping')
    op.drop_table('warehouse_store_mapping')
    op.create_table(
        'inventory_operator_stores',
        sa.Column('operator_username', sa.String(50), sa.ForeignKey('users_master.username', ondelete='CASCADE'), primary_key=True),
        sa.Column('store_code', sa.String(50), sa.ForeignKey('blinkit_store_master.store_code'), primary_key=True),
    )
    op.alter_column('inventory_entries', 'product_batch_no', new_column_name='batch_no')
    op.alter_column('inventory_entries', 'submission_id', new_column_name='batch_id')
    for old, new in INDEX_RENAMES:
        op.execute(f"ALTER INDEX IF EXISTS {new} RENAME TO {old}")
    for old, new in reversed(TABLE_RENAMES):
        op.execute(f"ALTER SEQUENCE IF EXISTS {new}_id_seq RENAME TO {old}_id_seq")
        op.execute(f"ALTER INDEX IF EXISTS {new}_pkey RENAME TO {old}_pkey")
        op.execute(f"ALTER TABLE {new} RENAME TO {old}")
