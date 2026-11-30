# app/services/inventory_access.py - Who may see / enter what in the Blinkit
# Inventory Portal. Single place for the mapping rules, used by Register, the
# Assign Access mapping endpoint and every /inventory endpoint.
#
# Rules (30 Nov 2026 — the warehouse/store mapping decides the stores):
#   Bisleri Inventory Operator : >= 1 warehouse. May enter / see stock for the
#                                stores mapped to those warehouses.
#   Blinkit Inventory Viewer   : exactly 1 Blinkit store. Sees that store's stock
#                                from every warehouse mapped to it.
#   IT Admin                   : sees everything; entry is checked against the mapping too.
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import UsersMaster, LocationMaster
from app.models.inventory import (
    BlinkitStoreMaster, WarehouseStoreMapping, InventoryOperatorWarehouse, InventoryViewerStore,
)
from app.utils.roles import normalize_roles, INVENTORY_OPERATOR, INVENTORY_VIEWER


def mapped_stores(db: Session, warehouses: Iterable[str]) -> list:
    wh = list(warehouses)
    if not wh:
        return []
    return sorted({s for (s,) in db.query(WarehouseStoreMapping.store_code)
                   .filter(WarehouseStoreMapping.warehouse_code.in_(wh)).all()})


def mapped_warehouses(db: Session, store_code: Optional[str]) -> list:
    if not store_code:
        return []
    return sorted({w for (w,) in db.query(WarehouseStoreMapping.warehouse_code)
                   .filter(WarehouseStoreMapping.store_code == store_code).all()})


def get_access(db: Session, username: str) -> dict:
    """What is stored for the user (warehouses / store_code) plus what follows
    from the mapping (derived_stores for an operator, derived_warehouses for a viewer)."""
    warehouses = [w for (w,) in db.query(InventoryOperatorWarehouse.warehouse_code)
                  .filter(InventoryOperatorWarehouse.username == username)
                  .order_by(InventoryOperatorWarehouse.warehouse_code).all()]
    st = db.query(InventoryViewerStore).filter(InventoryViewerStore.username == username).first()
    store_code = st.store_code if st else None
    return {"warehouses": warehouses, "store_code": store_code,
            "derived_stores": mapped_stores(db, warehouses),
            "derived_warehouses": mapped_warehouses(db, store_code)}


def set_access(db: Session, username: str, role_string: Optional[str],
               warehouses: Optional[Iterable[str]], store_code: Optional[str]) -> None:
    """Validate and REPLACE a user's portal mapping (no commit here).
    Users without a portal role simply have their mapping cleared."""
    roles = set(normalize_roles(role_string))
    is_op, is_viewer = INVENTORY_OPERATOR in roles, INVENTORY_VIEWER in roles
    wh = sorted({(w or "").strip() for w in (warehouses or []) if (w or "").strip()})
    sc = (store_code or "").strip().upper() or None

    if is_op:
        if not wh:
            raise HTTPException(status_code=400, detail="Select at least one warehouse for this Inventory Operator.")
        known = {c for (c,) in db.query(LocationMaster.warehouse_code)
                 .filter(LocationMaster.warehouse_code.in_(wh)).all()}
        missing = [w for w in wh if w not in known]
        if missing:
            raise HTTPException(status_code=400, detail=f"Unknown warehouse: {', '.join(missing)}")
    if is_viewer:
        if not sc:
            raise HTTPException(status_code=400, detail="Blinkit store is required for a Blinkit Inventory Viewer.")
        store = db.query(BlinkitStoreMaster).filter(BlinkitStoreMaster.store_code == sc).first()
        if not store:
            raise HTTPException(status_code=400, detail=f"Unknown Blinkit store: {sc}")

    db.query(InventoryOperatorWarehouse).filter(InventoryOperatorWarehouse.username == username).delete()
    db.query(InventoryViewerStore).filter(InventoryViewerStore.username == username).delete()
    if is_op:
        for w in wh:
            db.add(InventoryOperatorWarehouse(username=username, warehouse_code=w))
    if is_viewer:
        db.add(InventoryViewerStore(username=username, store_code=sc))


def user_scope(db: Session, user: UsersMaster) -> dict:
    """What the signed-in user may see and enter.

    warehouses / stores : None = no limit on what they can SEE (IT Admin).
    pairs               : the (warehouse, store) pairs a new line may use — always
                          taken from the mapping table.
    all_warehouses      : a viewer sees his store's stock from every warehouse.
    """
    roles = set(normalize_roles(user.role))
    rows = db.query(WarehouseStoreMapping.warehouse_code, WarehouseStoreMapping.store_code).all()
    if "itadmin" in roles:
        return {"kind": "admin", "warehouses": None, "stores": None,
                "pairs": {(w, s) for (w, s) in rows}, "all_warehouses": False}
    acc = get_access(db, user.username)
    if INVENTORY_OPERATOR in roles:
        whs = set(acc["warehouses"])
        pairs = {(w, s) for (w, s) in rows if w in whs}
        return {"kind": "operator", "warehouses": whs, "stores": {s for (_, s) in pairs},
                "pairs": pairs, "all_warehouses": False}
    if INVENTORY_VIEWER in roles:
        sc = acc["store_code"]
        return {"kind": "viewer", "warehouses": set(acc["derived_warehouses"]),
                "stores": {sc} if sc else set(),
                "pairs": set(), "all_warehouses": True}
    raise HTTPException(status_code=403, detail="You do not have access to the Inventory Portal")
