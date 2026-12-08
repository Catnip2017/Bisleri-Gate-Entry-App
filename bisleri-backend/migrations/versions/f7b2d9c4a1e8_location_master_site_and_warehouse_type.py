"""location_master: site_type and warehouse_type (Blinkit Inventory Portal warehouse master)

Revision ID: f7b2d9c4a1e8
Revises: e6a1c4d9b7f3
Create Date: 2026-12-08 00:00:00.000000

The new Warehouse Master Excel from Bisleri carries two more columns, kept as they are:

  location_master.site_type        'Depo', 'Plant' ... (Excel 'Site Type')
  location_master.warehouse_type   (Excel 'Warehouse type')

Both are optional text columns. Existing rows keep NULL until the warehouse master is loaded
(python scripts/load_inventory_masters.py --warehouses <file>). Nothing else changes; no data is
removed. Downgrade drops the two columns.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'f7b2d9c4a1e8'
down_revision: Union[str, None] = 'e6a1c4d9b7f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('location_master', sa.Column('site_type', sa.String(50), nullable=True))
    op.add_column('location_master', sa.Column('warehouse_type', sa.String(50), nullable=True))


def downgrade() -> None:
    op.drop_column('location_master', 'warehouse_type')
    op.drop_column('location_master', 'site_type')
