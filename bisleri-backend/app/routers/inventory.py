# app/routers/inventory.py - Blinkit Inventory Portal API (26 Nov 2026).
#
# Roles: Bisleri Inventory Operator (no warehouses assigned since 8 Dec 2026: sees every warehouse
# and line, picks the warehouse he enters stock for, the stores come from the warehouse/store
# mapping, edits only the lines he entered), Blinkit Inventory Viewer (read-only, own
# Blinkit store, from every warehouse mapped to it), IT Admin (read-only,
# everything; maintains the warehouse/store mapping).
# SKU names are shown without the rate / item number (app/utils/sku_names.py).
#
# Masters: item_master (SKU code = item_number, SKU name = product_name),
# blinkit_store_master (store_code / store_name), location_master (warehouses —
# the warehouse name is copied onto each line when it is saved),
# warehouse_store_mapping (which warehouse serves which store — 30 Nov 2026).
#
# Rules agreed with the business:
#   - an entry is the stock HELD on a date. Before Submit All a line can be edited or
#     removed on screen; after it, the operator can edit or withdraw it (reason required) and
#     every change is kept in inventory_entry_history (30 Nov 2026). Withdrawn lines stay in the
#     database but are left out of every view, total and export.
#   - a repeat of date + store + warehouse + SKU raises a warning (pop-up); if the operator
#     accepts, both lines are saved and both are counted
#   - date must be today or later (Asia/Kolkata); no past dates
#   - quantity = whole cases > 0; batch and mfg date optional, free format
#   - Excel upload: every valid row is accepted, invalid rows are reported
#   - one search covers at most 92 days (export up to 366 days)
#   - viewers never receive batch, mfg date, warehouse code, SKU code or entered-by
import io
import re
import uuid
from datetime import date, datetime, timedelta
from typing import List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.services.security import block_phone_download, log_download
from app.utils.excel_safe import neutralize_formulas
from app.auth import get_current_user
from app.database import get_db
from app.models import UsersMaster, LocationMaster, ItemMaster
from app.models.inventory import (
    BlinkitStoreMaster, InventorySubmission, InventoryEntry, InventoryEntryHistory, WarehouseStoreMapping,
)
from app.services.inventory_access import user_scope
from app.services.security import audit, diff, client_ip  # noqa: F401
from app.utils.errors import internal_error
from app.utils.sku_names import SkuCatalog, clean_sku_name, sku_key

router = APIRouter(prefix="/inventory", tags=["Inventory Portal"])

IST = ZoneInfo("Asia/Kolkata")
MAX_SEARCH_DAYS = 92
MAX_EXPORT_DAYS = 366
MAX_UPLOAD_ROWS = 5000
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


def _today() -> date:
    return datetime.now(IST).date()


def _wh_names(db: Session, codes=None) -> dict:
    q = db.query(LocationMaster.warehouse_code, LocationMaster.warehouse_name)
    if codes is not None:
        q = q.filter(LocationMaster.warehouse_code.in_(list(codes) or [""]))
    return {c: n for (c, n) in q.all()}


def _store_names(db: Session, codes=None) -> dict:
    q = db.query(BlinkitStoreMaster.store_code, BlinkitStoreMaster.store_name)
    if codes is not None:
        q = q.filter(BlinkitStoreMaster.store_code.in_(list(codes) or [""]))
    return {c: n for (c, n) in q.all()}


def _store_options(db: Session, scope: dict) -> list:
    """Blinkit store dropdown (from blinkit_store_master), limited to the user's scope.
    IT Admin sees every store, operators the stores mapped to their warehouses."""
    names = _store_names(db, scope["stores"])
    return [{"code": c, "name": names[c] or "", "label": f"{c} — {names[c]}" if names[c] else c}
            for c in sorted(names)]


def _catalog(db: Session) -> SkuCatalog:
    return SkuCatalog(db.query(ItemMaster.Item_number, ItemMaster.Product_name).all())


# ── Lookups ───────────────────────────────────────────────────────────────────
@router.get("/lookups")
def lookups(db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    try:
        db.query(InventoryEntry.id).limit(1).all()
    except ProgrammingError:
        # Tables not created yet (migration c4e8a1f7d2b9 not applied) —
        # say so plainly instead of a generic server error.
        db.rollback()
        raise HTTPException(status_code=503, detail="The Inventory Portal is not set up on this database yet "
                            "(run 'alembic upgrade head' on the backend, then load the item and store masters).")
    scope = user_scope(db, current_user)
    names = _wh_names(db, scope["warehouses"])
    with_stores = {w for (w, _) in scope["pairs"]}
    return {
        "kind": scope["kind"],
        "username": current_user.username,
        "today": _today().isoformat(),
        # every warehouse; "mapped" = at least one Blinkit store is mapped to it (the screen can
        # switch between the mapped warehouses and all of them)
        "warehouses": [{"code": c, "name": names.get(c) or "", "mapped": c in with_stores} for c in sorted(names)],
        "stores": _store_options(db, scope),
        # which warehouse serves which store — the entry form shows only these pairs
        "pairs": [{"warehouse_code": w, "store_code": s} for (w, s) in sorted(scope["pairs"])],
        "warehouses_without_stores": sorted(c for c in names if c not in with_stores)
        if scope["kind"] in ("operator", "admin") else [],
        "max_search_days": MAX_SEARCH_DAYS,
    }


@router.get("/stores")
def list_stores(db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    """Blinkit store master for the User Management store picker (IT Admin)."""
    from app.utils.roles import normalize_roles
    if "itadmin" not in normalize_roles(current_user.role):
        raise HTTPException(status_code=403, detail="Only IT Admins can list Blinkit stores")
    try:
        rows = db.query(BlinkitStoreMaster.store_code, BlinkitStoreMaster.store_name) \
            .filter(BlinkitStoreMaster.is_active.is_(True)).order_by(BlinkitStoreMaster.store_code).all()
    except ProgrammingError:
        db.rollback()
        raise HTTPException(status_code=503, detail="The Inventory Portal is not set up on this database yet.")
    return [{"code": c, "name": n or "", "label": f"{c} — {n}" if n else c} for (c, n) in rows]


@router.get("/skus")
def search_skus(
    q: str = Query("", max_length=100),
    limit: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UsersMaster = Depends(get_current_user),
):
    """One entry per product name (the rate and extra spaces are dropped; items that differ only in
    rate are one product). "code" is the item number the line is saved against; screens never show it."""
    user_scope(db, current_user)   # any portal user
    return _catalog(db).products(q)[:limit]


# ── Dashboard (operator / IT Admin) ───────────────────────────────────────────
@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    scope = user_scope(db, current_user)
    if scope["kind"] == "viewer":
        raise HTTPException(status_code=403, detail="Dashboard is not available for your role")
    q = db.query(InventoryEntry).filter(InventoryEntry.inv_date == _today())
    q = _apply_scope(q, scope)
    lines, cases, stores = q.with_entities(
        func.count(InventoryEntry.id),
        func.coalesce(func.sum(InventoryEntry.quantity), 0),
        func.count(func.distinct(InventoryEntry.store_code)),
    ).one()
    # operators: the warehouses that have Blinkit stores mapped (they are not assigned any)
    names = _wh_names(db, {w for (w, _) in scope["pairs"]} if scope["kind"] == "operator" else scope["warehouses"])
    return {
        "today": _today().isoformat(),
        "lines_today": int(lines or 0),
        "cases_today": int(cases or 0),
        "stores_today": int(stores or 0),
        "warehouses": [{"code": c, "name": names.get(c) or ""} for c in sorted(names)],
    }


# ── Validation shared by manual submit and Excel upload ───────────────────────
def _parse_date(v) -> Optional[date]:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"'{s}' is not a valid date (use DD/MM/YYYY)")


class _Checker:
    """Validates one line against the user's scope; caches master lookups."""

    def __init__(self, db: Session, scope: dict):
        self.db, self.scope, self.today = db, scope, _today()
        self.catalog = _catalog(db)
        self.store_names = _store_names(db, scope["stores"])
        self.wh_names = _wh_names(db, scope["warehouses"])

    def sku(self, code: Optional[str], name: Optional[str]):
        code = (code or "").strip()
        if " — " in code:                       # picked from the dropdown template: "CODE — NAME"
            code = code.split(" — ", 1)[0].strip()
        name = (name or "").strip()
        if code:                                # an item number (old files / screens that send one)
            if code not in self.catalog.name_of_code:
                raise ValueError(f"SKU code '{code}' not found in item master")
            return code, self.catalog.display(code)
        if name:                                # the name picked by the user, rate and spacing ignored
            hit = self.catalog.resolve_name(name)
            if not hit:
                raise ValueError(f"SKU '{name}' not found in item master")
            return hit
        raise ValueError("SKU is missing")

    def wh_store(self, store_raw, wh_raw):
        """Store + warehouse of one line: in scope, in the masters, and a mapped pair."""
        store = (str(store_raw or "")).strip().upper()
        if not store:
            raise ValueError("Store code is missing")
        if self.scope["stores"] is not None and store not in self.scope["stores"]:
            raise ValueError(f"Store '{store}' is not available to you")
        if store not in self.store_names:
            raise ValueError(f"Store '{store}' is not in the Blinkit store master")
        wh = (str(wh_raw or "")).strip().upper()
        if not wh:
            raise ValueError("Warehouse code is missing")
        if self.scope["warehouses"] is not None and wh not in self.scope["warehouses"]:
            raise ValueError(f"Warehouse '{wh}' is not available to you")
        if wh not in self.wh_names:
            raise ValueError(f"Warehouse '{wh}' is not in the location master")
        pairs = self.scope["pairs"]
        if not any(w == wh for (w, _) in pairs):
            raise ValueError(f"No Blinkit stores are mapped to warehouse '{wh}' — ask IT Admin to map them")
        if (wh, store) not in pairs:
            raise ValueError(f"Warehouse '{wh}' does not serve store '{store}' (not in the warehouse/store mapping)")
        return store, wh

    @staticmethod
    def qty(q) -> int:
        try:
            qf = float(str(q).strip())
        except (TypeError, ValueError):
            raise ValueError("Quantity must be a whole number of cases")
        if qf != int(qf) or int(qf) < 1:
            raise ValueError("Quantity must be a whole number of cases (1 or more)")
        return int(qf)

    def check(self, raw: dict) -> dict:
        d = _parse_date(raw.get("inv_date"))
        if not d:
            raise ValueError("Date is missing")
        if d < self.today:
            raise ValueError("Date is in the past — only today or a future date is allowed")
        store, wh = self.wh_store(raw.get("store_code"), raw.get("warehouse_code"))
        sku_code, sku_name = self.sku(raw.get("sku_code"), raw.get("sku_name"))
        qty = self.qty(raw.get("quantity"))
        mfg = _parse_date(raw.get("mfg_date"))
        if mfg and mfg > d:
            raise ValueError("Manufacturing date is after the inventory date")
        batch = (str(raw.get("batch_no") or "")).strip() or None
        return {
            "inv_date": d.isoformat(), "store_code": store, "store_name": self.store_names.get(store) or "",
            "warehouse_code": wh, "warehouse_name": self.wh_names.get(wh) or "",
            "sku_code": sku_code, "sku_name": sku_name, "quantity": qty,
            "batch_no": batch[:100] if batch else None,
            "mfg_date": mfg.isoformat() if mfg else None,
        }


# ── Submit All ────────────────────────────────────────────────────────────────
class LineIn(BaseModel):
    inv_date: str
    store_code: str
    warehouse_code: str
    sku_code: Optional[str] = None
    sku_name: Optional[str] = None
    quantity: float
    batch_no: Optional[str] = None
    mfg_date: Optional[str] = None


class BatchIn(BaseModel):
    source: str = "manual"           # 'manual' | 'upload'
    file_name: Optional[str] = None
    lines: List[LineIn]


@router.post("/batches")
def submit_batch(payload: BatchIn, db: Session = Depends(get_db),
                 current_user: UsersMaster = Depends(get_current_user)):
    scope = user_scope(db, current_user)
    if scope["kind"] != "operator":
        raise HTTPException(status_code=403, detail="Only Bisleri Inventory Operators can enter inventory")
    if not payload.lines:
        raise HTTPException(status_code=400, detail="No lines to submit")
    if len(payload.lines) > MAX_UPLOAD_ROWS:
        raise HTTPException(status_code=400, detail=f"At most {MAX_UPLOAD_ROWS} lines per submission")
    checker = _Checker(db, scope)
    good, errors = [], []
    for i, ln in enumerate(payload.lines):
        try:
            good.append(checker.check(ln.model_dump()))
        except ValueError as e:
            errors.append({"index": i, "error": str(e)})
    if not good:
        raise HTTPException(status_code=400, detail={"message": "No valid lines to save", "errors": errors})
    try:
        submission = InventorySubmission(
            source="upload" if payload.source == "upload" else "manual",
            file_name=(payload.file_name or None) and payload.file_name[:255],
            line_count=len(good), created_by=current_user.username,
        )
        db.add(submission)
        db.flush()
        for g in good:
            db.add(InventoryEntry(
                submission_id=submission.id, inv_date=date.fromisoformat(g["inv_date"]),
                store_code=g["store_code"], warehouse_code=g["warehouse_code"],
                warehouse_name=g["warehouse_name"] or None,
                sku_code=g["sku_code"], sku_name=g["sku_name"], quantity=g["quantity"],
                product_batch_no=g["batch_no"],
                mfg_date=date.fromisoformat(g["mfg_date"]) if g["mfg_date"] else None,
                created_by=current_user.username,
            ))
        db.commit()
    except Exception as e:
        db.rollback()
        raise internal_error("Could not save inventory", e)
    return {"batch_id": submission.id, "saved": len(good), "errors": errors}


# ── Excel template + upload check ─────────────────────────────────────────────
# SKU is picked / typed by NAME only (8 Dec 2026); the item number is never shown. Older files that still
# carry a "SKU Code" column are read as before.
TEMPLATE_HEADERS = ["Date (DD/MM/YYYY)", "BIPL Warehouse Code", "Blinkit Store Code", "SKU Name",
                    "Quantity (cases)", "Batch (optional)", "Manufacturing Date (optional)"]
# both templates use the same column order (the upload reads columns by header name, so older files still work)
TEMPLATE_HEADERS_GUIDED = ["Date (DD/MM/YYYY)", "BIPL Warehouse Code", "Blinkit Store Code", "SKU Name",
                           "Quantity (cases)", "Batch (optional)", "Manufacturing Date (optional)"]


@router.get("/template")
def download_template(request: Request, db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    block_phone_download(db, current_user, request, "Inventory upload template")
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    scope = user_scope(db, current_user)
    if scope["kind"] not in ("operator", "admin"):      # IT Admin: try the page / check a file (nothing is saved)
        raise HTTPException(status_code=403, detail="Only Bisleri Inventory Operators can upload inventory")
    wh = _wh_names(db, scope["warehouses"])             # every warehouse (a store must be mapped to it to take stock)
    stores = _store_names(db, {s for (_, s) in scope["pairs"]})
    custs = sorted(stores)
    wb = Workbook()
    ws = wb.active
    ws.title = "Inventory"
    ws.append(TEMPLATE_HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0F6B46")
    for i, w in enumerate([18, 20, 16, 40, 16, 18, 26], start=1):
        ws.column_dimensions[chr(64 + i)].width = w
    lists = wb.create_sheet("Lists")
    lists.append(["Blinkit store codes", "Warehouses", "Warehouse name", "Store name"])
    codes = sorted(wh)
    for i in range(max(len(custs), len(wh))):
        lists.append([custs[i] if i < len(custs) else None,
                      codes[i] if i < len(codes) else None,
                      wh[codes[i]] if i < len(codes) else None,
                      stores[custs[i]] if i < len(custs) else None])
    if wh:
        dv2 = DataValidation(type="list", formula1=f"=Lists!$B$2:$B${len(wh) + 1}", allow_blank=False)
        ws.add_data_validation(dv2); dv2.add("B2:B5001")
    if custs:
        dv = DataValidation(type="list", formula1=f"=Lists!$A$2:$A${len(custs) + 1}", allow_blank=False)
        ws.add_data_validation(dv); dv.add("C2:C5001")
    notes = wb.create_sheet("How to fill")
    for line in [
        "One row per stock line. Required: Date, BIPL Warehouse Code, Blinkit Store Code, SKU Name, Quantity.",
        "Date must be today or a future date (DD/MM/YYYY). Past dates are rejected.",
        "Quantity is in whole cases (1 or more). Batch and Manufacturing Date are optional.",
        "Each store must be one that is mapped to the warehouse on the same row (see the Lists sheet of the dropdown template). The warehouse name is filled in automatically.",
        f"Maximum {MAX_UPLOAD_ROWS} rows per file. Correct rows are accepted; rows with errors are listed back to you.",
    ]:
        notes.append([line])
    notes.column_dimensions["A"].width = 120
    buf = io.BytesIO(); neutralize_formulas(wb); wb.save(buf); buf.seek(0)
    log_download(db, current_user, request, "Inventory upload template", dict(request.query_params), None, None)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="Inventory_Upload_Template.xlsx"'},
    )


@router.get("/template/guided")
def download_guided_template(request: Request, db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    """Dropdown template: every choice is picked from a list, nothing to type except
    Quantity, Batch and Mfg date. The store list follows the warehouse picked on the
    same row (warehouse -> store mapping). The plain template stays as it is."""
    block_phone_download(db, current_user, request, "Inventory dropdown template")
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    scope = user_scope(db, current_user)
    if scope["kind"] not in ("operator", "admin"):
        raise HTTPException(status_code=403, detail="Only Bisleri Inventory Operators can upload inventory")
    pairs = sorted(scope["pairs"])                      # (warehouse, store), grouped by warehouse
    if not pairs:
        raise HTTPException(status_code=400, detail="No Blinkit stores are mapped to your warehouses yet — ask IT Admin to map them")
    wh = _wh_names(db, scope["warehouses"])             # every warehouse; the store list follows the mapping
    wh_codes = sorted(wh)
    store_codes = sorted({s for (_, s) in pairs})
    stores = _store_names(db, store_codes)
    skus = _catalog(db).products()                      # one entry per product name, no item numbers
    today = _today()
    last = MAX_UPLOAD_ROWS + 1
    nP, nS, nW = len(pairs), max(len(skus), 1), len(wh_codes)

    wb = Workbook()
    ws = wb.active
    ws.title = "Inventory"
    ws.append(TEMPLATE_HEADERS_GUIDED)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0F6B46")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[1].height = 32
    for i, w in enumerate([18, 20, 18, 44, 16, 18, 26], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"

    lists = wb.create_sheet("Lists")
    lists.append(["Download date", "Warehouse", "Store (for that warehouse)", None, "SKU Name", None, None,
                  "Warehouse code", "Warehouse name", None, "Store code", "Store name"])
    for c in lists[1]:
        c.font = Font(bold=True)
    lists.cell(row=2, column=1, value=today).number_format = "DD/MM/YYYY"
    for i, (w, s) in enumerate(pairs):
        lists.cell(row=2 + i, column=2, value=w)
        lists.cell(row=2 + i, column=3, value=s)
    for i, p in enumerate(skus):
        lists.cell(row=2 + i, column=5, value=p["name"])
    for i, c in enumerate(wh_codes):
        # the picked value is "CODE | NAME", so typing part of the warehouse name also finds it
        lists.cell(row=2 + i, column=8, value=f"{c} | {wh.get(c)}" if wh.get(c) else c)
        lists.cell(row=2 + i, column=9, value=wh.get(c) or "")
    for i, c in enumerate(store_codes):
        lists.cell(row=2 + i, column=11, value=c)
        lists.cell(row=2 + i, column=12, value=stores.get(c) or "")
    for col, w in zip("ABCEHIKL", [14, 14, 24, 44, 16, 30, 14, 28]):
        lists.column_dimensions[col].width = w

    def add_dv(dv, rng):
        dv.showErrorMessage = True
        ws.add_data_validation(dv)
        dv.add(rng)

    add_dv(DataValidation(type="date", operator="greaterThanOrEqual", formula1="TODAY()", allow_blank=True,
                          errorTitle="Date", error="Enter today or a later date as DD/MM/YYYY (no upper limit)."), f"A2:A{last}")
    add_dv(DataValidation(type="list", formula1=f"=Lists!$H$2:$H${nW + 1}", allow_blank=False,
                          errorTitle="Pick a warehouse", error="Choose one of your warehouses from the list."), f"B2:B{last}")
    add_dv(DataValidation(
        type="list", allow_blank=False,
        formula1=(f'=OFFSET(Lists!$C$1,MATCH(IFERROR(LEFT($B2,FIND(" | ",$B2)-1),$B2),Lists!$B$2:$B${nP + 1},0),0,'
                  f'COUNTIF(Lists!$B$2:$B${nP + 1},IFERROR(LEFT($B2,FIND(" | ",$B2)-1),$B2)),1)'),
        errorTitle="Pick a store", error="Pick the warehouse first, then a store served by that warehouse."), f"C2:C{last}")
    add_dv(DataValidation(type="list", formula1=f"=Lists!$E$2:$E${nS + 1}", allow_blank=False,
                          errorTitle="Pick a SKU", error="Choose a SKU name from the list (type part of the name to find it)."), f"D2:D{last}")
    add_dv(DataValidation(type="whole", operator="greaterThanOrEqual", formula1="1", allow_blank=False,
                          errorTitle="Quantity", error="Enter whole cases, 1 or more."), f"E2:E{last}")
    add_dv(DataValidation(type="date", operator="lessThanOrEqual", formula1="TODAY()", allow_blank=True,
                          errorTitle="Manufacturing date", error="Enter a date up to today, as DD/MM/YYYY."), f"G2:G{last}")
    for r in range(2, last + 1):
        ws.cell(row=r, column=1).number_format = "DD/MM/YYYY"
        ws.cell(row=r, column=7).number_format = "DD/MM/YYYY"
        # the date fills itself (download day) once a warehouse is picked on the row; type over it to change
        ws.cell(row=r, column=1, value=f'=IF($B{r}="","",Lists!$A$2)')

    notes = wb.create_sheet("How to fill")
    for line in [
        "Fill each row left to right. Click a cell and use its arrow to pick the value from the list.",
        "Date: fills in with the day this file was downloaded once you pick a warehouse. Type over it to use another day - today or any later date (no upper limit). Past dates are rejected.",
        "BIPL Warehouse Code: pick your warehouse - each entry reads CODE | NAME, so you can type part of the code or the name to find it.  Blinkit Store Code: the list shows only the stores served by the warehouse picked on the same row.",
        "SKU Name: click the arrow and pick, or start typing part of the product name to find it (newer Microsoft 365 narrows the list as you type).",
        "Quantity: whole cases, 1 or more.  Batch is typed (optional).  Manufacturing Date is optional, up to today.",
        "The warehouse list holds every warehouse; a warehouse with no Blinkit store mapped shows an empty store list and cannot be uploaded until IT Admin maps a store. The lists are fixed when this file is downloaded - if warehouses, stores or SKUs change, download a fresh template.",
        "Pasting over cells skips the dropdown checks - the upload still checks every row and lists the ones with errors.",
        f"Maximum {MAX_UPLOAD_ROWS} rows per file.",
    ]:
        notes.append([line])
    notes.column_dimensions["A"].width = 130
    buf = io.BytesIO(); neutralize_formulas(wb, skip_sheets=("Inventory",)); wb.save(buf); buf.seek(0)
    log_download(db, current_user, request, "Inventory dropdown template", dict(request.query_params), None, None)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="Inventory_Upload_Template_Dropdown.xlsx"'},
    )


def _norm_header(h) -> str:
    return re.sub(r"[^a-z]", "", str(h or "").lower())


@router.post("/upload/check")
async def upload_check(file: UploadFile = File(...), db: Session = Depends(get_db),
                       current_user: UsersMaster = Depends(get_current_user)):
    from openpyxl import load_workbook

    scope = user_scope(db, current_user)
    if scope["kind"] not in ("operator", "admin"):      # IT Admin: try the page / check a file (nothing is saved)
        raise HTTPException(status_code=403, detail="Only Bisleri Inventory Operators can upload inventory")
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Please upload the .xlsx template")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="File is larger than 5 MB")
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Could not read the file — is it a valid Excel (.xlsx)?")
    ws = wb["Inventory"] if "Inventory" in wb.sheetnames else wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = next(rows, None)
    if not header:
        raise HTTPException(status_code=400, detail="The file is empty")
    h = [_norm_header(x) for x in header]

    def col(*keys, exclude=()):
        for i, x in enumerate(h):
            if any(k in x for k in keys) and not any(e in x for e in exclude):
                return i
        return None

    idx = {
        "inv_date": col("date", exclude=("manufactur", "mfg")),
        "store_code": col("store", exclude=("name",)),
        "warehouse_code": col("warehouse", exclude=("name",)),
        "sku_code": col("skucode", "itemcode", "itemnumber"),
        "sku_name": col("skuname", "productname"),
        "quantity": col("quantity", "qty", "cases"),
        "batch_no": col("batch"),
        "mfg_date": col("manufactur", "mfg"),
    }
    missing = [k for k in ("inv_date", "store_code", "warehouse_code", "quantity") if idx[k] is None]
    if idx["sku_code"] is None and idx["sku_name"] is None:
        missing.append("sku_code")
    if missing:
        raise HTTPException(status_code=400, detail=f"Missing column(s): {', '.join(missing)} — please use the template")

    checker = _Checker(db, scope)
    good, errors, total = [], [], 0
    for rnum, r in enumerate(rows, start=2):
        if r is None or all(v is None or str(v).strip() == "" for v in r):
            continue
        total += 1
        if total > MAX_UPLOAD_ROWS:
            errors.append({"row": rnum, "error": f"More than {MAX_UPLOAD_ROWS} rows — remaining rows ignored"})
            break
        raw = {k: (r[i] if i is not None and i < len(r) else None) for k, i in idx.items()}
        if isinstance(raw["warehouse_code"], str) and " | " in raw["warehouse_code"]:
            raw["warehouse_code"] = raw["warehouse_code"].split(" | ", 1)[0].strip()    # dropdown value "CODE | NAME"
        if all(v is None or str(v).strip() == "" for k, v in raw.items() if k not in ("inv_date", "sku_name")):
            total -= 1                  # only the pre-filled date: an empty row, not a line
            continue
        try:
            g = checker.check(raw)
            g["row"] = rnum
            good.append(g)
        except ValueError as e:
            errors.append({"row": rnum, "error": str(e)})
    return {"file_name": file.filename, "total_rows": total, "valid": good, "errors": errors}


# ── View / History / Export ───────────────────────────────────────────────────
def _apply_scope(q, scope, active: bool = True):
    # withdrawn lines are left out of every view, total and export (active=False shows only those)
    q = q.filter(InventoryEntry.is_active.is_(active))
    # a viewer sees his store's stock from every warehouse, not only those mapped today
    if scope["warehouses"] is not None and not scope.get("all_warehouses"):
        q = q.filter(InventoryEntry.warehouse_code.in_(list(scope["warehouses"]) or [""]))
    if scope["stores"] is not None:
        q = q.filter(InventoryEntry.store_code.in_(list(scope["stores"]) or [""]))
    return q


def _filtered(db, scope, date_from: date, date_to: date, warehouses: Optional[str], stores: Optional[str], max_days: int,
              active: bool = True):
    if date_to < date_from:
        raise HTTPException(status_code=400, detail="'To' date is before 'From' date")
    if (date_to - date_from).days + 1 > max_days:
        raise HTTPException(status_code=400, detail=f"Please choose a range of at most {max_days} days")
    q = db.query(InventoryEntry).filter(InventoryEntry.inv_date >= date_from, InventoryEntry.inv_date <= date_to)
    q = _apply_scope(q, scope, active)
    wl = [w.strip().upper() for w in (warehouses or "").split(",") if w.strip()]
    if wl:
        q = q.filter(InventoryEntry.warehouse_code.in_(wl))
    sl = [c.strip().upper() for c in (stores or "").split(",") if c.strip()]
    if sl:
        q = q.filter(InventoryEntry.store_code.in_(sl))
    return q


def _as_viewer(scope: dict, as_viewer: bool) -> bool:
    """A Blinkit viewer always gets the viewer layout. The IT Admin can ask for it
    (as_viewer=true) to preview that layout; the data scope is not changed."""
    return scope["kind"] == "viewer" or (scope["kind"] == "admin" and bool(as_viewer))


def _row(e: InventoryEntry, wh_names: dict, store_names: dict, viewer: bool) -> dict:
    # sku_name is always the clean name (no rate / spacing). For operators and IT Admin the row also
    # carries sku_code and created_by as data the screens need (edit, "own line" test); the screens
    # never display the SKU code.
    base = {
        "id": e.id,
        "inv_date": e.inv_date.isoformat(),
        "store_code": e.store_code,
        "store_name": store_names.get(e.store_code) or "",
        "warehouse_name": e.warehouse_name or wh_names.get(e.warehouse_code, ""),
        "sku_name": clean_sku_name(e.sku_name) or e.sku_code,
        "quantity": e.quantity,
        "updated_at": (e.updated_at or e.created_at).isoformat() if (e.updated_at or e.created_at) else None,
        "edited": e.updated_at is not None,
    }
    if not viewer:
        base.update({
            "warehouse_code": e.warehouse_code,
            "sku_code": e.sku_code,
            "batch_no": e.product_batch_no,
            "mfg_date": e.mfg_date.isoformat() if e.mfg_date else None,
            "created_by": e.created_by,
            "updated_by": e.updated_by,
            "is_active": bool(e.is_active),
        })
    return base


@router.get("/entries")
def list_entries(
    date_from: date = Query(...),
    date_to: date = Query(...),
    warehouses: Optional[str] = Query(None, max_length=2000),
    stores: Optional[str] = Query(None, max_length=2000),
    as_viewer: bool = Query(False),
    withdrawn: bool = Query(False),          # operators / IT Admin: show the withdrawn lines instead
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: UsersMaster = Depends(get_current_user),
):
    scope = user_scope(db, current_user)
    if withdrawn and scope["kind"] == "viewer":
        raise HTTPException(status_code=403, detail="Withdrawn lines are not available for your role")
    q = _filtered(db, scope, date_from, date_to, warehouses, stores, MAX_SEARCH_DAYS, active=not withdrawn)
    total, cases = q.with_entities(func.count(InventoryEntry.id),
                                   func.coalesce(func.sum(InventoryEntry.quantity), 0)).one()
    rows = q.order_by(InventoryEntry.inv_date.desc(), InventoryEntry.created_at.desc(), InventoryEntry.id.desc()) \
        .offset((page - 1) * page_size).limit(page_size).all()
    names = _wh_names(db, {r.warehouse_code for r in rows if not r.warehouse_name})
    snames = _store_names(db, {r.store_code for r in rows})
    viewer = _as_viewer(scope, as_viewer)
    return {
        "total": int(total or 0), "total_cases": int(cases or 0),
        "page": page, "page_size": page_size,
        "results": [_row(r, names, snames, viewer) for r in rows],
    }


@router.get("/export")
def export_entries(
    request: Request,
    date_from: date = Query(...),
    date_to: date = Query(...),
    warehouses: Optional[str] = Query(None, max_length=2000),
    stores: Optional[str] = Query(None, max_length=2000),
    as_viewer: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: UsersMaster = Depends(get_current_user),
):
    block_phone_download(db, current_user, request, "Inventory export")
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    scope = user_scope(db, current_user)
    q = _filtered(db, scope, date_from, date_to, warehouses, stores, MAX_EXPORT_DAYS)
    viewer = _as_viewer(scope, as_viewer)
    names = _wh_names(db)
    snames = _store_names(db)
    if viewer:
        heads = ["Date", "Store Code", "Store Name", "BIPL Warehouse Name", "SKU Name", "Quantity (cases)",
                 "Updated Date & Time"]
    else:
        heads = ["Date", "Store Code", "Store Name", "BIPL Warehouse Code", "BIPL Warehouse Name",
                 "SKU Name", "Quantity (cases)", "Batch", "Mfg. Date", "Entered By", "Updated Date & Time"]
    try:
        wb = Workbook(); ws = wb.active; ws.title = "Inventory"
        ws.append(heads)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="0F6B46")
        q = q.order_by(InventoryEntry.inv_date.desc(), InventoryEntry.created_at.desc())
        for e in q.yield_per(2000):
            ca = e.updated_at or e.created_at
            if ca is not None and ca.tzinfo is None:
                ca = ca.replace(tzinfo=ZoneInfo("UTC"))
            upd = ca.astimezone(IST).strftime("%d/%m/%Y %H:%M") if ca else None
            d = e.inv_date.strftime("%d/%m/%Y")
            whn = e.warehouse_name or names.get(e.warehouse_code, "")
            sn = snames.get(e.store_code) or ""
            if viewer:
                ws.append([d, e.store_code, sn, whn, clean_sku_name(e.sku_name) or e.sku_code, e.quantity, upd])
            else:
                ws.append([d, e.store_code, sn, e.warehouse_code, whn,
                           clean_sku_name(e.sku_name) or e.sku_code, e.quantity, e.product_batch_no,
                           e.mfg_date.strftime("%d/%m/%Y") if e.mfg_date else None, e.created_by, upd])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i in range(1, len(heads) + 1):
            ws.column_dimensions[chr(64 + i)].width = 20
        buf = io.BytesIO(); neutralize_formulas(wb); wb.save(buf); buf.seek(0)
    except Exception as e:
        raise internal_error("Export error", e)
    fname = f"Inventory_{date_from.isoformat()}_to_{date_to.isoformat()}.xlsx"
    log_download(db, current_user, request, "Inventory export", dict(request.query_params), ws.max_row - 1, fname)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ── Duplicate check before Submit All ─────────────────────────────────────────
# Stock is "held on a date", so the same date + store + warehouse + SKU twice is
# probably a mistake (double click, file uploaded twice). The screen asks first;
# if the operator accepts, both lines are saved and both are counted.
@router.post("/batches/duplicates")
def check_duplicates(payload: BatchIn, db: Session = Depends(get_db),
                     current_user: UsersMaster = Depends(get_current_user)):
    scope = user_scope(db, current_user)
    if scope["kind"] != "operator":
        raise HTTPException(status_code=403, detail="Only Bisleri Inventory Operators can enter inventory")
    if len(payload.lines) > MAX_UPLOAD_ROWS:
        raise HTTPException(status_code=400, detail=f"At most {MAX_UPLOAD_ROWS} lines per submission")
    checker = _Checker(db, scope)
    items = []
    for i, ln in enumerate(payload.lines):
        try:
            g = checker.check(ln.model_dump())
        except ValueError:
            continue                      # invalid lines are reported by Submit All itself
        items.append((i, (g["inv_date"], g["store_code"], g["warehouse_code"], sku_key(g["sku_name"])), g))
    if not items:
        return {"duplicates": []}
    q = db.query(InventoryEntry).filter(
        InventoryEntry.is_active.is_(True),
        InventoryEntry.inv_date.in_({date.fromisoformat(k[0]) for _, k, _ in items}),
        InventoryEntry.store_code.in_({k[1] for _, k, _ in items}),
        InventoryEntry.warehouse_code.in_({k[2] for _, k, _ in items}),
    ).order_by(InventoryEntry.created_at.desc(), InventoryEntry.id.desc())
    saved: dict = {}
    for e in q.all():       # same product = same clean name (items that differ only in rate are one product)
        saved.setdefault((e.inv_date.isoformat(), e.store_code, e.warehouse_code, sku_key(e.sku_name)), []).append(e)
    groups: dict = {}
    for i, k, _ in items:
        groups.setdefault(k, []).append(i)
    out = []
    for i, k, g in items:
        sv, same = saved.get(k, []), [x for x in groups[k] if x != i]
        if not sv and not same:
            continue
        out.append({
            "index": i, "inv_date": g["inv_date"], "store_code": g["store_code"], "store_name": g["store_name"],
            "warehouse_code": g["warehouse_code"], "warehouse_name": g["warehouse_name"],
            "sku_code": g["sku_code"], "sku_name": g["sku_name"], "quantity": g["quantity"],
            "also_in_list": same,         # other line numbers of this submission with the same key
            "saved": [{"id": e.id, "quantity": e.quantity, "created_by": e.created_by,
                       "created_at": e.created_at.isoformat() if e.created_at else None,
                       "batch_no": e.product_batch_no} for e in sv[:5]],
        })
    return {"duplicates": out}


# ── Edit / withdraw a saved line, with history (30 Nov 2026) ──────────────────
HISTORY_LABELS = {
    "inv_date": "Date", "warehouse_code": "BIPL warehouse", "store_code": "Blinkit store", "sku_code": "SKU",
    "quantity": "Cases", "product_batch_no": "Batch", "mfg_date": "Mfg. date", "is_active": "Active",
}


def _hv(v):
    """History value: dates as ISO text, everything else as text, empty as NULL."""
    if v is None or v == "":
        return None
    return v.isoformat() if isinstance(v, (date, datetime)) else str(v)


def _need_reason(reason) -> str:
    r = (reason or "").strip()
    if len(r) < 3:
        raise HTTPException(status_code=400, detail="Please give a reason for the change (at least 3 characters)")
    return r[:500]


def _own_active_entry(db: Session, current_user: UsersMaster, entry_id: int):
    scope = user_scope(db, current_user)
    if scope["kind"] != "operator":
        raise HTTPException(status_code=403, detail="Only Bisleri Inventory Operators can change saved lines")
    e = db.query(InventoryEntry).filter(InventoryEntry.id == entry_id).first()
    if not e or not e.is_active:
        raise HTTPException(status_code=404, detail="Line not found (it may already be withdrawn)")
    if e.created_by != current_user.username:
        raise HTTPException(status_code=403, detail="You can only change lines you entered yourself")
    return scope, e


class EntryEdit(BaseModel):
    reason: str
    inv_date: Optional[str] = None
    warehouse_code: Optional[str] = None
    store_code: Optional[str] = None
    sku_code: Optional[str] = None
    quantity: Optional[float] = None
    batch_no: Optional[str] = None        # empty clears it
    mfg_date: Optional[str] = None        # empty clears it
    allow_duplicate: bool = False         # set after the operator accepted the duplicate warning


class EntryWithdraw(BaseModel):
    reason: str


@router.patch("/entries/{entry_id}")
def edit_entry(entry_id: int, payload: EntryEdit, db: Session = Depends(get_db),
               current_user: UsersMaster = Depends(get_current_user)):
    """Change a saved line (only the fields sent). A reason is required; the old and new
    value of every changed field go to inventory_entry_history."""
    scope, e = _own_active_entry(db, current_user, entry_id)
    reason = _need_reason(payload.reason)
    sent = payload.model_fields_set
    checker = _Checker(db, scope)
    try:
        new_date = e.inv_date
        if "inv_date" in sent:
            d = _parse_date(payload.inv_date)
            if not d:
                raise ValueError("Date is missing")
            if d != e.inv_date:
                if d < checker.today:
                    raise ValueError("Date is in the past — only today or a future date is allowed")
                new_date = d
        store, wh = e.store_code, e.warehouse_code
        want_wh = (payload.warehouse_code or "").strip().upper() if "warehouse_code" in sent else wh
        want_st = (payload.store_code or "").strip().upper() if "store_code" in sent else store
        if want_wh != wh or want_st != store:       # an unchanged pair is not re-checked against today's mapping
            store, wh = checker.wh_store(want_st, want_wh)
        sku_code, sku_name = e.sku_code, e.sku_name
        if "sku_code" in sent and (payload.sku_code or "").strip() != e.sku_code:
            new_code, new_name = checker.sku(payload.sku_code, None)
            if sku_key(new_name) != sku_key(e.sku_name):      # the same product under another rate is no change
                sku_code, sku_name = new_code, new_name
        qty = checker.qty(payload.quantity) if "quantity" in sent else e.quantity
        mfg = _parse_date(payload.mfg_date) if "mfg_date" in sent else e.mfg_date
        if mfg and mfg > new_date:
            raise ValueError("Manufacturing date is after the inventory date")
        batch = e.product_batch_no
        if "batch_no" in sent:
            b = (payload.batch_no or "").strip()
            batch = b[:100] if b else None
    except ValueError as ex:
        raise HTTPException(status_code=400, detail=str(ex))

    old = {"inv_date": e.inv_date, "warehouse_code": e.warehouse_code, "store_code": e.store_code,
           "sku_code": e.sku_code, "quantity": e.quantity, "product_batch_no": e.product_batch_no,
           "mfg_date": e.mfg_date}
    new = {"inv_date": new_date, "warehouse_code": wh, "store_code": store, "sku_code": sku_code,
           "quantity": qty, "product_batch_no": batch, "mfg_date": mfg}
    changes = [(f, _hv(old[f]), _hv(new[f])) for f in new if _hv(old[f]) != _hv(new[f])]
    if not changes:
        raise HTTPException(status_code=400, detail="Nothing was changed")
    if not payload.allow_duplicate and any(f in ("inv_date", "warehouse_code", "store_code", "sku_code") for f, _, _ in changes):
        twins = [t for t in db.query(InventoryEntry).filter(
            InventoryEntry.is_active.is_(True), InventoryEntry.id != e.id, InventoryEntry.inv_date == new_date,
            InventoryEntry.store_code == store, InventoryEntry.warehouse_code == wh,
        ).all() if sku_key(t.sku_name) == sku_key(sku_name)]
        if twins:
            raise HTTPException(status_code=409, detail={
                "message": "A line for the same date, store, warehouse and SKU is already saved.",
                "duplicates": [{"id": t.id, "quantity": t.quantity, "created_by": t.created_by} for t in twins[:5]],
            })
    try:
        ref = str(uuid.uuid4())
        for f, o, n in changes:
            db.add(InventoryEntryHistory(entry_id=e.id, change_ref=ref, action="edit", field_name=f,
                                         old_value=o, new_value=n, reason=reason, changed_by=current_user.username))
        e.inv_date, e.store_code, e.warehouse_code = new_date, store, wh
        e.sku_code, e.sku_name, e.quantity = sku_code, sku_name, qty
        e.product_batch_no, e.mfg_date = batch, mfg
        if wh != old["warehouse_code"]:
            e.warehouse_name = checker.wh_names.get(wh) or None
        e.updated_by, e.updated_at = current_user.username, func.now()
        cat = checker.catalog
        shown = lambda f, v: (cat.display(v) if f == "sku_code" and v else v)     # SKU shown by name, never by number
        audit(db, current_user.username, "inventory_line_edited", None,
              {"summary": f"line {e.id}: " + "; ".join(f"{HISTORY_LABELS.get(f, f)} {shown(f, o) or '—'} → {shown(f, n) or '—'}" for f, o, n in changes),
               "entry_id": e.id, "change_ref": ref}, reason)
        db.commit()
        db.refresh(e)
    except Exception as ex:
        db.rollback()
        raise internal_error("Could not save the change", ex)
    return {"saved": True, "changed": [f for f, _, _ in changes],
            "entry": _row(e, _wh_names(db, [e.warehouse_code]), _store_names(db, [e.store_code]), False)}


@router.post("/entries/{entry_id}/withdraw")
def withdraw_entry(entry_id: int, payload: EntryWithdraw, db: Session = Depends(get_db),
                   current_user: UsersMaster = Depends(get_current_user)):
    """Withdraw a saved line: it stays in the database and its history, but is left out of
    every view, total and export."""
    _, e = _own_active_entry(db, current_user, entry_id)
    reason = _need_reason(payload.reason)
    try:
        db.add(InventoryEntryHistory(entry_id=e.id, change_ref=str(uuid.uuid4()), action="withdraw",
                                     field_name="is_active", old_value="true", new_value="false",
                                     reason=reason, changed_by=current_user.username))
        e.is_active = False
        e.updated_by, e.updated_at = current_user.username, func.now()
        audit(db, current_user.username, "inventory_line_withdrawn", None,
              {"summary": f"line {e.id}: {e.inv_date.isoformat()} {e.store_code} {e.warehouse_code} {clean_sku_name(e.sku_name) or e.sku_code} — {e.quantity} case(s)",
               "entry_id": e.id}, reason)
        db.commit()
    except Exception as ex:
        db.rollback()
        raise internal_error("Could not withdraw the line", ex)
    return {"withdrawn": True, "id": entry_id}


@router.get("/entries/{entry_id}/history")
def entry_history(entry_id: int, db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    """Everything that happened to one saved line (operators and IT Admin see the history of every line)."""
    scope = user_scope(db, current_user)
    if scope["kind"] not in ("operator", "admin"):
        raise HTTPException(status_code=403, detail="The change history is not available for your role")
    e = db.query(InventoryEntry).filter(InventoryEntry.id == entry_id).first()
    if not e:
        raise HTTPException(status_code=404, detail="Line not found")
    cat = _catalog(db)
    rows = db.query(InventoryEntryHistory).filter(InventoryEntryHistory.entry_id == entry_id) \
        .order_by(InventoryEntryHistory.changed_at.desc(), InventoryEntryHistory.id.desc()).all()
    events: dict = {}
    for r in rows:
        ev = events.setdefault(r.change_ref, {
            "change_ref": r.change_ref, "action": r.action, "changed_by": r.changed_by,
            "changed_at": r.changed_at.isoformat() if r.changed_at else None, "reason": r.reason, "changes": [],
        })
        is_sku = r.field_name == "sku_code"          # stored as item numbers; shown as names
        ev["changes"].append({"field": r.field_name, "label": HISTORY_LABELS.get(r.field_name, r.field_name),
                              "old": cat.display(r.old_value) if is_sku and r.old_value else r.old_value,
                              "new": cat.display(r.new_value) if is_sku and r.new_value else r.new_value})
    return {
        "entry": _row(e, _wh_names(db, [e.warehouse_code]), _store_names(db, [e.store_code]), False),
        "created_by": e.created_by, "created_at": e.created_at.isoformat() if e.created_at else None,
        "events": list(events.values()),
    }


# ── Cases by SKU (stock held on ONE date) ─────────────────────────────────────
@router.get("/sku-summary")
def sku_summary(
    date_from: date = Query(...),
    date_to: date = Query(...),
    on_date: Optional[date] = Query(None),
    warehouses: Optional[str] = Query(None, max_length=2000),
    stores: Optional[str] = Query(None, max_length=2000),
    as_viewer: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: UsersMaster = Depends(get_current_user),
):
    """Cases per SKU for the current filters on one date. Stock is held on a date, so days are
    never added together: the date defaults to the latest date in the search."""
    scope = user_scope(db, current_user)
    q = _filtered(db, scope, date_from, date_to, warehouses, stores, MAX_SEARCH_DAYS)
    dates = [d for (d,) in q.with_entities(InventoryEntry.inv_date).distinct()
             .order_by(InventoryEntry.inv_date.desc()).all()]
    if not dates:
        return {"on_date": None, "dates": [], "total_cases": 0, "rows": []}
    chosen = on_date if on_date in dates else dates[0]
    got = q.filter(InventoryEntry.inv_date == chosen).with_entities(
        InventoryEntry.sku_code, InventoryEntry.sku_name,
        func.coalesce(func.sum(InventoryEntry.quantity), 0), func.count(InventoryEntry.id),
    ).group_by(InventoryEntry.sku_code, InventoryEntry.sku_name).all()
    merged: dict = {}
    for code, name, cases, lines in got:       # one row per product: items that differ only in rate are added together
        shown = clean_sku_name(name) or code
        m = merged.setdefault(sku_key(shown), {"sku_name": shown, "cases": 0, "lines": 0})
        m["cases"] += int(cases or 0)
        m["lines"] += int(lines or 0)
    rows = sorted(merged.values(), key=lambda r: (-r["cases"], r["sku_name"] or ""))
    return {"on_date": chosen.isoformat(), "dates": [d.isoformat() for d in dates],
            "total_cases": sum(r["cases"] for r in rows), "rows": rows}


# ── Warehouse / store mapping (IT Admin) — 30 Nov 2026 ───────────────────────
# Which BIPL warehouse serves which Blinkit store. Loaded from the client's
# Excel (scripts/load_inventory_masters.py --mapping) and maintained here.
def _require_admin(user: UsersMaster):
    from app.utils.roles import normalize_roles
    if "itadmin" not in normalize_roles(user.role):
        raise HTTPException(status_code=403, detail="Only IT Admins can view or change the warehouse/store mapping")


def _mapping_by_warehouse(db: Session) -> dict:
    out: dict = {}
    for w, s in db.query(WarehouseStoreMapping.warehouse_code, WarehouseStoreMapping.store_code).all():
        out.setdefault(w, []).append(s)
    return {w: sorted(v) for w, v in out.items()}


@router.get("/mapping")
def get_mapping(db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    """Every warehouse with its mapped Blinkit stores, plus the store master (for the picker)."""
    _require_admin(current_user)
    try:
        by_wh = _mapping_by_warehouse(db)
        whs = db.query(LocationMaster.warehouse_code, LocationMaster.warehouse_name) \
            .order_by(LocationMaster.warehouse_code).all()
        stores = db.query(BlinkitStoreMaster.store_code, BlinkitStoreMaster.store_name) \
            .filter(BlinkitStoreMaster.is_active.is_(True)).order_by(BlinkitStoreMaster.store_code).all()
    except ProgrammingError:
        db.rollback()
        raise HTTPException(status_code=503, detail="The Inventory Portal is not set up on this database yet "
                            "(run 'alembic upgrade head' on the backend).")
    return {
        "warehouses": [{"code": c, "name": n or "", "stores": by_wh.get(c, [])} for (c, n) in whs],
        "stores": [{"code": c, "name": n or "", "label": f"{c} — {n}" if n else c} for (c, n) in stores],
    }


class MappingIn(BaseModel):
    stores: List[str] = []


@router.put("/mapping/{warehouse_code}")
def put_mapping(warehouse_code: str, payload: MappingIn, request: Request,
                db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    """REPLACE the Blinkit stores one warehouse serves."""
    _require_admin(current_user)
    wh = (warehouse_code or "").strip()
    if not db.query(LocationMaster.warehouse_code).filter(LocationMaster.warehouse_code == wh).first():
        raise HTTPException(status_code=404, detail=f"Unknown warehouse: {wh}")
    wanted = sorted({(c or "").strip().upper() for c in payload.stores if (c or "").strip()})
    known = {c for (c,) in db.query(BlinkitStoreMaster.store_code).filter(BlinkitStoreMaster.store_code.in_(wanted or [""])).all()}
    bad = [c for c in wanted if c not in known]
    if bad:
        raise HTTPException(status_code=400, detail=f"Unknown Blinkit store: {', '.join(bad)}")
    before = sorted(s for (s,) in db.query(WarehouseStoreMapping.store_code)
                    .filter(WarehouseStoreMapping.warehouse_code == wh).all())
    try:
        db.query(WarehouseStoreMapping).filter(WarehouseStoreMapping.warehouse_code == wh).delete()
        for c in wanted:
            db.add(WarehouseStoreMapping(warehouse_code=wh, store_code=c, created_by=current_user.username))
        db.flush()
        changes = diff({"stores": before}, {"stores": wanted})
        if changes:
            audit(db, current_user.username, "inventory_mapping_changed", wh, {"changes": changes},
                  None, client_ip(request))
        db.commit()
    except Exception as e:
        db.rollback()
        raise internal_error("Could not save the mapping", e)
    return {"code": wh, "stores": wanted}
