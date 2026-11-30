"""Inventory Portal: edit / withdraw saved stock lines, with a history of every change

Revision ID: e6a1c4d9b7f3
Revises: d5f9b3c8a2e6
Create Date: 2026-11-30 00:00:00.000000

Stock lines can now be corrected after Submit All (30 Nov 2026), and nothing is lost:

  inventory_entries.updated_by / updated_at   who last edited the line and when (empty = never)
  inventory_entries.is_active                 false = withdrawn; the row stays, but is left out of
                                              every view, total, SKU summary and export
  inventory_entry_history                     new: one row per changed field (old value, new value,
                                              who, when, reason). Fields of one edit share change_ref.

Existing rows are kept: every current line becomes is_active = true.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'e6a1c4d9b7f3'
down_revision: Union[str, None] = 'd5f9b3c8a2e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_BigId = sa.BigInteger()


def upgrade() -> None:
    op.add_column('inventory_entries', sa.Column('updated_by', sa.String(50), nullable=True))
    op.add_column('inventory_entries', sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('inventory_entries', sa.Column('is_active', sa.Boolean(), nullable=False,
                                                 server_default=sa.true()))
    op.create_table(
        'inventory_entry_history',
        sa.Column('id', _BigId, primary_key=True, autoincrement=True),
        sa.Column('entry_id', _BigId, sa.ForeignKey('inventory_entries.id'), nullable=False),
        sa.Column('change_ref', sa.String(36), nullable=False),
        sa.Column('action', sa.String(10), nullable=False),
        sa.Column('field_name', sa.String(50), nullable=False),
        sa.Column('old_value', sa.String(255), nullable=True),
        sa.Column('new_value', sa.String(255), nullable=True),
        sa.Column('reason', sa.String(500), nullable=False),
        sa.Column('changed_by', sa.String(50), nullable=False),
        sa.Column('changed_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("action IN ('edit','withdraw')", name='ck_inventory_entry_history_action'),
    )
    op.create_index('ix_inventory_entry_history_entry_id', 'inventory_entry_history', ['entry_id'])


def downgrade() -> None:
    op.drop_index('ix_inventory_entry_history_entry_id', table_name='inventory_entry_history')
    op.drop_table('inventory_entry_history')
    op.drop_column('inventory_entries', 'is_active')
    op.drop_column('inventory_entries', 'updated_at')
    op.drop_column('inventory_entries', 'updated_by')
