# app/models/inventory.py - Blinkit Inventory Portal (26 Nov 2026; tables renamed
# and warehouse/store mapping added 30 Nov 2026 so names read clearly in the DB).
# 10 Dec 2026: entries are per warehouse (store_code dropped). The store master, the mapping and the
# viewer-store tables below are kept but UNUSED.
#
#   blinkit_store_master          Blinkit stores, keyed by the store code Bisleri keeps
#   warehouse_store_mapping       which BIPL warehouse serves which Blinkit store (many-to-many)
#   inventory_submissions         one row per "Submit All" (manual list or Excel upload)
#   inventory_entries             one row per stock line (stock held on a date). Operators can
#                                 edit or withdraw a line; every change is kept in
#   inventory_entry_history       one row per changed field: old value, new value, who, when, why
#   inventory_operator_warehouses warehouses a Bisleri operator works for (many)
#   inventory_viewer_stores       the ONE Blinkit store of a Blinkit viewer
#
# What a user may enter / see follows from the mapping (30 Nov 2026):
#   operator -> his warehouses -> the stores mapped to those warehouses
#   viewer   -> his store      -> the warehouses mapped to that store
#
# SKUs come from item_master (SKU = item_number) and warehouses from
# location_master (both already in bisleri_ecosystem).
from sqlalchemy import (
    Boolean, Column, BigInteger, Integer, String, Date, DateTime, ForeignKey, Index, CheckConstraint,
)
from sqlalchemy.sql import func, expression
from app.database import Base

# BIGINT identity on Postgres; plain INTEGER on SQLite so the test suite's
# in-memory DB can autoincrement.
_BigId = BigInteger().with_variant(Integer, "sqlite")


class BlinkitStoreMaster(Base):
    __tablename__ = "blinkit_store_master"

    id = Column(Integer, primary_key=True, autoincrement=True)
    store_code = Column(String(50), nullable=False, unique=True)   # code Bisleri maintains for the store
    store_name = Column(String(255), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=expression.true())
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WarehouseStoreMapping(Base):
    """Which BIPL warehouse serves which Blinkit store. Many-to-many: a warehouse
    serves several stores and a store can be served by several warehouses.
    Entries are not tied to this table, so removing a pair never touches old stock."""
    __tablename__ = "warehouse_store_mapping"
    __table_args__ = (Index("ix_warehouse_store_mapping_store_code", "store_code"),)

    warehouse_code = Column(String(50), ForeignKey("location_master.warehouse_code"), primary_key=True)
    store_code = Column(String(50), ForeignKey("blinkit_store_master.store_code"), primary_key=True)
    created_by = Column(String(50), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class InventorySubmission(Base):
    __tablename__ = "inventory_submissions"

    id = Column(_BigId, primary_key=True, autoincrement=True)
    source = Column(String(10), nullable=False)            # 'manual' | 'upload'
    file_name = Column(String(255), nullable=True)
    line_count = Column(Integer, nullable=False, default=0)
    created_by = Column(String(50), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class InventoryEntry(Base):
    __tablename__ = "inventory_entries"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_inventory_entries_quantity_positive"),
        Index("ix_inventory_entries_date_wh", "inv_date", "warehouse_code"),
        Index("ix_inventory_entries_date_wh_sku", "inv_date", "warehouse_code", "sku_code"),
    )

    id = Column(_BigId, primary_key=True, autoincrement=True)
    submission_id = Column(_BigId, ForeignKey("inventory_submissions.id"), nullable=False, index=True)
    inv_date = Column(Date, nullable=False)
    warehouse_code = Column(String(50), ForeignKey("location_master.warehouse_code"), nullable=False)
    warehouse_name = Column(String(255), nullable=True)     # copied from location_master on save
    sku_code = Column(String(255), ForeignKey("item_master.item_number"), nullable=False)  # = item_number
    sku_name = Column(String(255), nullable=True)           # copy of item_master.product_name
    quantity = Column(Integer, nullable=False)              # cases / jars, whole number
    product_batch_no = Column(String(100), nullable=True)   # the product's batch (optional)
    mfg_date = Column(Date, nullable=True)
    created_by = Column(String(50), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # set when an operator edits the line (empty = never edited); see inventory_entry_history
    updated_by = Column(String(50), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=True)
    # False = withdrawn by an operator. The row stays (history keeps the reason) but is left
    # out of every view, total, SKU summary and export.
    is_active = Column(Boolean, nullable=False, default=True, server_default=expression.true())


class InventoryEntryHistory(Base):
    """Audit trail of saved stock lines: one row per changed field. Fields changed in the
    same edit share a change_ref. A withdrawal is one row with field_name 'is_active'."""
    __tablename__ = "inventory_entry_history"
    __table_args__ = (
        CheckConstraint("action IN ('edit','withdraw')", name="ck_inventory_entry_history_action"),
        Index("ix_inventory_entry_history_entry_id", "entry_id"),
    )

    id = Column(_BigId, primary_key=True, autoincrement=True)
    entry_id = Column(_BigId, ForeignKey("inventory_entries.id"), nullable=False)
    change_ref = Column(String(36), nullable=False)        # groups the fields of one edit
    action = Column(String(10), nullable=False)            # 'edit' | 'withdraw'
    field_name = Column(String(50), nullable=False)        # e.g. quantity, inv_date, sku_code, is_active
    old_value = Column(String(255), nullable=True)
    new_value = Column(String(255), nullable=True)
    reason = Column(String(500), nullable=False)
    changed_by = Column(String(50), nullable=False)
    changed_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class InventoryOperatorWarehouse(Base):
    __tablename__ = "inventory_operator_warehouses"

    username = Column(String(50), ForeignKey("users_master.username", ondelete="CASCADE"), primary_key=True)
    warehouse_code = Column(String(50), ForeignKey("location_master.warehouse_code"), primary_key=True)


class InventoryViewerStore(Base):
    __tablename__ = "inventory_viewer_stores"

    username = Column(String(50), ForeignKey("users_master.username", ondelete="CASCADE"), primary_key=True)
    store_code = Column(String(50), ForeignKey("blinkit_store_master.store_code"), nullable=False, index=True)
