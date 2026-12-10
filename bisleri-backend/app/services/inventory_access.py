# app/services/inventory_access.py - Who may see / enter what in the Blinkit
# Inventory Portal. Single place for the access rules, used by Register, the
# Assign Access endpoint and every /inventory endpoint.
#
# Rules (10 Dec 2026 — warehouse level only; the Blinkit store is no longer used):
#   Bisleri Inventory Operator : assigned one or more BIPL warehouses (Bisleri assigns one per user
#                                for now). Enters and sees stock of those warehouses only; the
#                                warehouse follows the login. Any operator of a warehouse can edit
#                                or withdraw that warehouse's lines.
#   Blinkit Inventory Viewer   : no store and no warehouse assignment; sees the stock of every
#                                warehouse (read-only).
#   IT Admin                   : sees everything; can try the entry page but cannot submit.
# The tables blinkit_store_master, warehouse_store_mapping and inventory_viewer_stores are kept
# but nothing here reads or writes them any more.
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import UsersMaster, LocationMaster
from app.models.inventory import InventoryOperatorWarehouse
from app.utils.roles import normalize_roles, INVENTORY_OPERATOR, INVENTORY_VIEWER


def get_access(db: Session, username: str) -> dict:
    """The warehouses stored for the user (operators only; empty for everyone else)."""
    warehouses = [w for (w,) in db.query(InventoryOperatorWarehouse.warehouse_code)
                  .filter(InventoryOperatorWarehouse.username == username)
                  .order_by(InventoryOperatorWarehouse.warehouse_code).all()]
    return {"warehouses": warehouses}


def set_access(db: Session, username: str, role_string: Optional[str],
               warehouses: Optional[Iterable[str]], store_code: Optional[str] = None) -> None:
    """Validate and REPLACE a user's portal assignment (no commit here).
    An operator needs at least one warehouse; other users have none (their rows are cleared).
    store_code is accepted for older clients and ignored."""
    roles = set(normalize_roles(role_string))
    is_op = INVENTORY_OPERATOR in roles
    wh = sorted({(w or "").strip().upper() for w in (warehouses or []) if (w or "").strip()})

    if is_op:
        if not wh:
            raise HTTPException(status_code=400, detail="Select the warehouse for this Bisleri Inventory Operator.")
        known = {c for (c,) in db.query(LocationMaster.warehouse_code)
                 .filter(LocationMaster.warehouse_code.in_(wh)).all()}
        bad = [c for c in wh if c not in known]
        if bad:
            raise HTTPException(status_code=400, detail=f"Unknown warehouse: {', '.join(bad)}")

    db.query(InventoryOperatorWarehouse).filter(InventoryOperatorWarehouse.username == username).delete()
    if is_op:
        for c in wh:
            db.add(InventoryOperatorWarehouse(username=username, warehouse_code=c))


def user_scope(db: Session, user: UsersMaster) -> dict:
    """What the signed-in user may see and enter.

    kind       : 'admin' | 'operator' | 'viewer'
    warehouses : None = every warehouse; otherwise the set of warehouses the user is limited to
                 (an operator's assigned warehouses — an empty set means none assigned yet).
    """
    roles = set(normalize_roles(user.role))
    if "itadmin" in roles:
        return {"kind": "admin", "warehouses": None}
    if INVENTORY_OPERATOR in roles:
        return {"kind": "operator", "warehouses": set(get_access(db, user.username)["warehouses"])}
    if INVENTORY_VIEWER in roles:
        return {"kind": "viewer", "warehouses": None}
    raise HTTPException(status_code=403, detail="You do not have access to the Inventory Portal")
