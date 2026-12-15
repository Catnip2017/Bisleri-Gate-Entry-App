# app/routers/inventory.py - Blinkit Inventory Portal API (26 Nov 2026; warehouse level since 10 Dec 2026).
#
# Roles: Bisleri Inventory Operator (assigned one or more BIPL warehouses — one per user for now;
# enters and sees the stock of those warehouses; any operator of a warehouse can edit or withdraw its
# lines), Blinkit Inventory Viewer (read-only, sees every warehouse; one summed figure per
# warehouse + SKU + date), IT Admin (read-only, everything).
# The Blinkit store is NOT used any more (store tables are kept but unused).
# SKU names are shown without the rate / item number (app/utils/sku_names.py).
#
# Masters: item_master (SKU code = item_number, SKU name = product_name), location_master
# (warehouses — the warehouse name is copied onto each line when it is saved).
#
# Rules agreed with the business:
#   - an entry is the stock RESERVED for Blinkit on a date. The same SKU can be added several times
#     a day: every addition is its own row (INSERT, never an update) and the quantities add up in
#     the totals. Adding to a SKU already saved today asks for confirmation first and writes a
#     fixed sentence to the audit trail.
#   - before Submit All a line can be edited or removed on screen; after it, an operator of that
#     warehouse can edit or withdraw it (reason required) and every change is kept in
#     inventory_entry_history. Withdrawn lines stay in the database but are left out of every
#     view, total and export.
#   - the date is today only (Asia/Kolkata)
#   - quantity = whole cases / jars > 0; batch and mfg date optional, free format; nothing depends on batch
#   - Excel upload: every valid row is accepted, invalid rows are reported
#   - one search covers at most 92 days (export up to 366 days); newest date first
#   - viewers never receive batch, mfg date, warehouse code, SKU code, entered-by or line detail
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
    BlinkitStoreMaster, InventorySubmission, InventoryEntry, InventoryEntryHistory, InventoryOperatorWarehouse,
    WarehouseStoreMapping,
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
    names = _wh_names(db, scope["warehouses"])          # operator: his own warehouses; viewer / IT Admin: all
    assigned = {w for (w,) in db.query(InventoryOperatorWarehouse.warehouse_code).distinct().all()}
    return {
        "kind": scope["kind"],
        "username": current_user.username,
        "today": _today().isoformat(),
        # "assigned" = at least one Bisleri operator is assigned to the warehouse (the Blinkit
        # filter lists these by default, with a switch to show every warehouse)
        "warehouses": [{"code": c, "name": names.get(c) or "", "assigned": c in assigned} for c in sorted(names)],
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
    lines, cases = q.with_entities(
        func.count(InventoryEntry.id),
        func.coalesce(func.sum(InventoryEntry.quantity), 0),
    ).one()
    names = _wh_names(db, scope["warehouses"])
    return {
        "today": _today().isoformat(),
        "lines_today": int(lines or 0),
        "cases_today": int(cases or 0),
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

    def wh(self, wh_raw):
        """The warehouse of one line: in the user's scope and in the warehouse master. An operator with
        exactly one warehouse does not need to send it."""
        mine = self.scope["warehouses"]
        wh = (str(wh_raw or "")).strip().upper()
        if " | " in wh:                         # picked from the dropdown template: "CODE | NAME"
            wh = wh.split(" | ", 1)[0].strip()
        if mine is not None and not mine:
            raise ValueError("No warehouse is assigned to your login yet - ask IT Admin")
        if not wh:
            if mine is not None and len(mine) == 1:
                return next(iter(mine))
            raise ValueError("Warehouse code is missing")
        if mine is not None and wh not in mine:
            raise ValueError(f"Warehouse '{wh}' is not assigned to you")
        if wh not in self.wh_names:
            raise ValueError(f"Warehouse '{wh}' is not in the warehouse master")
        return wh

    @staticmethod
    def qty(q) -> int:
        try:
            qf = float(str(q).strip())
        except (TypeError, ValueError):
            raise ValueError("Cases/Jars must be a whole number")
        if qf != int(qf) or int(qf) < 1:
            raise ValueError("Cases/Jars must be a whole number (1 or more)")
        return int(qf)

    def check(self, raw: dict) -> dict:
        d = _parse_date(raw.get("inv_date")) or self.today          # a blank date means today
        if d != self.today:
            raise ValueError(f"Only today's date ({self.today.strftime('%d/%m/%Y')}) is allowed")
        wh = self.wh(raw.get("warehouse_code"))
        sku_code, sku_name = self.sku(raw.get("sku_code"), raw.get("sku_name"))
        qty = self.qty(raw.get("quantity"))
        mfg = _parse_date(raw.get("mfg_date"))
        if mfg and mfg > d:
            raise ValueError("Manufacturing date is after the inventory date")
        batch = (str(raw.get("batch_no") or "")).strip() or None
        return {
            "inv_date": d.isoformat(),
            "warehouse_code": wh, "warehouse_name": self.wh_names.get(wh) or "",
            "sku_code": sku_code, "sku_name": sku_name, "quantity": qty,
            "batch_no": batch[:100] if batch else None,
            "mfg_date": mfg.isoformat() if mfg else None,
        }


# ── Submit All ────────────────────────────────────────────────────────────────
class LineIn(BaseModel):
    inv_date: Optional[str] = None       # blank = today
    warehouse_code: Optional[str] = None  # blank = the operator's only warehouse
    sku_code: Optional[str] = None
    sku_name: Optional[str] = None
    quantity: float
    batch_no: Optional[str] = None
    mfg_date: Optional[str] = None


class BatchIn(BaseModel):
    source: str = "manual"           # 'manual' | 'upload'
    file_name: Optional[str] = None
    lines: List[LineIn]


def _saved_totals(db: Session, good: list) -> dict:
    """Active lines already saved for the dates / warehouses of these lines, per
    (date, warehouse, product): (number of lines, total cases)."""
    if not good:
        return {}
    q = db.query(InventoryEntry).filter(
        InventoryEntry.is_active.is_(True),
        InventoryEntry.inv_date.in_({date.fromisoformat(g["inv_date"]) for g in good}),
        InventoryEntry.warehouse_code.in_({g["warehouse_code"] for g in good}),
    )
    out: dict = {}
    for e in q.all():       # same product = same clean name (items that differ only in rate are one product)
        k = (e.inv_date.isoformat(), e.warehouse_code, sku_key(e.sku_name))
        n, c = out.get(k, (0, 0))
        out[k] = (n + 1, c + e.quantity)
    return out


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
        running = _saved_totals(db, good)          # {(date, warehouse, sku): (lines, cases)} already saved
        for g in good:
            k = (g["inv_date"], g["warehouse_code"], sku_key(g["sku_name"]))
            n_before, cases_before = running.get(k, (0, 0))
            if n_before:
                # the same SKU is added again: kept as its own row; a fixed sentence goes to the audit trail
                audit(db, current_user.username, "inventory_quantity_added", g["warehouse_code"],
                      {"summary": f"{g['warehouse_code']} · {g['sku_name']} · {g['inv_date']}: added {g['quantity']} "
                                  f"cases/jars to {cases_before} already saved today. Total now {cases_before + g['quantity']}."})
            running[k] = (n_before + 1, cases_before + g["quantity"])
            db.add(InventoryEntry(
                submission_id=submission.id, inv_date=date.fromisoformat(g["inv_date"]),
                warehouse_code=g["warehouse_code"],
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
# Both templates have the same columns in the same order. The date (today) is pre-filled; so is the
# warehouse for an operator with exactly one. Columns are read by header name, so older files that
# still carry a store column (ignored) or a "SKU Code" column keep working.
TEMPLATE_HEADERS = ["Date (DD/MM/YYYY)", "BIPL Warehouse Code", "SKU Name",
                    "Cases/Jars", "Batch (optional)", "Manufacturing Date (optional)"]
TEMPLATE_HEADERS_GUIDED = list(TEMPLATE_HEADERS)


def _template_scope(db, current_user):
    scope = user_scope(db, current_user)
    if scope["kind"] not in ("operator", "admin"):      # IT Admin: try the page / check a file (nothing is saved)
        raise HTTPException(status_code=403, detail="Only Bisleri Inventory Operators can upload inventory")
    wh = _wh_names(db, scope["warehouses"])
    if not wh:
        raise HTTPException(status_code=400, detail="No warehouse is assigned to your login yet - ask IT Admin")
    return scope, wh


def _fill_template_rows(ws, today, wh_value):
    """Pre-fill today's date (and the warehouse for a single-warehouse operator) on every row."""
    from openpyxl.styles import Font as _F  # noqa: F401
    for r in range(2, MAX_UPLOAD_ROWS + 2):
        c = ws.cell(row=r, column=1, value=today)
        c.number_format = "DD/MM/YYYY"
        if wh_value:
            ws.cell(row=r, column=2, value=wh_value)
        ws.cell(row=r, column=5).number_format = "@"
        ws.cell(row=r, column=6).number_format = "DD/MM/YYYY"


def _style_header(ws):
    from openpyxl.styles import Font, PatternFill, Alignment
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0F6B46")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[1].height = 32
    for i, w in enumerate([18, 30, 44, 14, 18, 26], start=1):
        ws.column_dimensions[chr(64 + i)].width = w
    ws.freeze_panes = "A2"


@router.get("/template")
def download_template(request: Request, db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    block_phone_download(db, current_user, request, "Inventory upload template")
    from openpyxl import Workbook
    from openpyxl.worksheet.datavalidation import DataValidation

    scope, wh = _template_scope(db, current_user)
    codes = sorted(wh)
    only = codes[0] if scope["warehouses"] is not None and len(codes) == 1 else None
    today = _today()
    wb = Workbook()
    ws = wb.active
    ws.title = "Inventory"
    ws.append(TEMPLATE_HEADERS)
    _style_header(ws)
    lists = wb.create_sheet("Lists")
    lists.append(["Warehouse code", "Warehouse name"])
    for c in codes:
        lists.append([c, wh[c]])
    _fill_template_rows(ws, today, only)
    dv = DataValidation(type="list", formula1=f"=Lists!$A$2:$A${len(codes) + 1}", allow_blank=False)
    dv.showErrorMessage = True
    ws.add_data_validation(dv); dv.add(f"B2:B{MAX_UPLOAD_ROWS + 1}")
    notes = wb.create_sheet("How to fill")
    for line in [
        "One row per stock line. Required: BIPL Warehouse Code, SKU Name, Cases/Jars. The date is today's date and is already filled in.",
        "Only today's date is accepted. If you open this file on another day, download a fresh template.",
        "Enter the stock reserved for Blinkit, not the total stock of the warehouse.",
        "BIPL Warehouse Code is already filled in for you when you have one warehouse; otherwise pick it from the list.",
        "Cases/Jars is a whole number, 1 or more (for 5 L and 10 L packs, 1 jar = 1 case). Batch and Manufacturing Date are optional.",
        "The same SKU can be added more than once on a day: the quantities add up. Each row is saved separately.",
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
    """Dropdown template: same columns as the plain one, with a SKU Name dropdown and (when the user has
    more than one warehouse) a warehouse dropdown. Warehouses read "CODE | NAME" so typing part of the
    name finds them; the upload keeps only the code."""
    block_phone_download(db, current_user, request, "Inventory dropdown template")
    from openpyxl import Workbook
    from openpyxl.worksheet.datavalidation import DataValidation

    scope, wh = _template_scope(db, current_user)
    codes = sorted(wh)
    label = lambda c: f"{c} | {wh[c]}" if wh.get(c) else c
    only = label(codes[0]) if scope["warehouses"] is not None and len(codes) == 1 else None
    skus = _catalog(db).products()                      # one entry per product name, no item numbers
    today = _today()
    nS = max(len(skus), 1)

    wb = Workbook()
    ws = wb.active
    ws.title = "Inventory"
    ws.append(TEMPLATE_HEADERS_GUIDED)
    _style_header(ws)
    lists = wb.create_sheet("Lists")
    lists.append(["Warehouse", "SKU Name"])
    for i, c in enumerate(codes):
        lists.cell(row=2 + i, column=1, value=label(c))
    for i, p in enumerate(skus):
        lists.cell(row=2 + i, column=2, value=p["name"])
    lists.column_dimensions["A"].width = 50
    lists.column_dimensions["B"].width = 44
    _fill_template_rows(ws, today, only)

    def add_dv(dv, rng):
        dv.showErrorMessage = True
        ws.add_data_validation(dv)
        dv.add(rng)

    last = MAX_UPLOAD_ROWS + 1
    add_dv(DataValidation(type="date", operator="equal", formula1="TODAY()", allow_blank=True,
                          errorTitle="Date", error="Only today's date is allowed."), f"A2:A{last}")
    add_dv(DataValidation(type="list", formula1=f"=Lists!$A$2:$A${len(codes) + 1}", allow_blank=False,
                          errorTitle="Pick a warehouse", error="Choose your warehouse from the list."), f"B2:B{last}")
    add_dv(DataValidation(type="list", formula1=f"=Lists!$B$2:$B${nS + 1}", allow_blank=False,
                          errorTitle="Pick a SKU", error="Choose a SKU name from the list (type part of the name to find it)."), f"C2:C{last}")
    add_dv(DataValidation(type="whole", operator="greaterThanOrEqual", formula1="1", allow_blank=False,
                          errorTitle="Cases/Jars", error="Enter a whole number, 1 or more."), f"D2:D{last}")
    add_dv(DataValidation(type="date", operator="lessThanOrEqual", formula1="TODAY()", allow_blank=True,
                          errorTitle="Manufacturing date", error="Enter a date up to today, as DD/MM/YYYY."), f"F2:F{last}")

    notes = wb.create_sheet("How to fill")
    for line in [
        "Fill each row left to right. Click a cell and use its arrow to pick the value from the list.",
        "Date: today's date is already filled in. Only today's date is accepted; if you open this file on another day, download a fresh template.",
        "Enter the stock reserved for Blinkit, not the total stock of the warehouse.",
        "BIPL Warehouse Code: already filled in when you have one warehouse; otherwise pick it. Each entry reads CODE | NAME, so you can type part of the code or the name to find it.",
        "SKU Name: click the arrow and pick, or start typing part of the product name to find it (newer Microsoft 365 narrows the list as you type).",
        "Cases/Jars: whole number, 1 or more (for 5 L and 10 L packs, 1 jar = 1 case).  Batch is typed (optional).  Manufacturing Date is optional, up to today.",
        "The same SKU can be added more than once on a day: the quantities add up. Each row is saved separately.",
        "The lists are fixed when this file is downloaded - if SKUs change, download a fresh template.",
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
        "warehouse_code": col("warehouse", exclude=("name",)),
        "sku_code": col("skucode", "itemcode", "itemnumber"),
        "sku_name": col("skuname", "productname"),
        "quantity": col("quantity", "qty", "cases"),
        "batch_no": col("batch"),
        "mfg_date": col("manufactur", "mfg"),
    }
    # the date (blank = today) and, for an operator with exactly one warehouse, the warehouse may be left out
    one_wh = scope["warehouses"] is not None and len(scope["warehouses"]) == 1
    missing = [k for k in (("quantity",) if one_wh else ("warehouse_code", "quantity")) if idx[k] is None]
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
        if all(v is None or str(v).strip() == "" for k, v in raw.items() if k not in ("inv_date", "warehouse_code")):
            total -= 1                  # only the pre-filled date / warehouse: an empty row, not a line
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
    # an operator sees only the lines of his own warehouse(s); viewers and IT Admin see every warehouse
    if scope["warehouses"] is not None:
        q = q.filter(InventoryEntry.warehouse_code.in_(list(scope["warehouses"]) or [""]))
    return q


def _filtered(db, scope, date_from: date, date_to: date, warehouses: Optional[str], max_days: int,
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
    return q


def _as_viewer(scope: dict, as_viewer: bool) -> bool:
    """A Blinkit viewer always gets the viewer layout. The IT Admin can ask for it
    (as_viewer=true) to preview that layout; the data scope is not changed."""
    return scope["kind"] == "viewer" or (scope["kind"] == "admin" and bool(as_viewer))


def _row(e: InventoryEntry, wh_names: dict, viewer: bool = False) -> dict:
    # sku_name is always the clean name (no rate / spacing). For operators and IT Admin the row also
    # carries sku_code and created_by as data the screens need (edit, "own line" test); the screens
    # never display the SKU code.
    base = {
        "id": e.id,
        "inv_date": e.inv_date.isoformat(),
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


def _viewer_rows(q, wh_names: dict) -> list:
    """What a Blinkit viewer sees: ONE summed figure per date + warehouse + SKU (the lines behind it,
    how many there were, who entered them and any batch stay with Bisleri). Newest date first."""
    got = q.with_entities(
        InventoryEntry.inv_date, InventoryEntry.warehouse_code, InventoryEntry.warehouse_name,
        InventoryEntry.sku_code, InventoryEntry.sku_name,
        func.coalesce(func.sum(InventoryEntry.quantity), 0),
        func.max(func.coalesce(InventoryEntry.updated_at, InventoryEntry.created_at)),
    ).group_by(InventoryEntry.inv_date, InventoryEntry.warehouse_code, InventoryEntry.warehouse_name,
               InventoryEntry.sku_code, InventoryEntry.sku_name).all()
    merged: dict = {}
    for d, wc, wn, code, name, cases, upd in got:    # items that differ only in rate are one product
        shown = clean_sku_name(name) or code
        k = (d, wc, sku_key(shown))
        m = merged.setdefault(k, {"inv_date": d, "warehouse_code": wc, "warehouse_name": wn or wh_names.get(wc, ""),
                                  "sku_name": shown, "quantity": 0, "updated_at": None})
        m["quantity"] += int(cases or 0)
        if upd is not None and (m["updated_at"] is None or upd > m["updated_at"]):
            m["updated_at"] = upd
    return sorted(merged.values(), key=lambda r: (-r["inv_date"].toordinal(), r["warehouse_name"] or "", r["sku_name"]))


def _viewer_out(r: dict) -> dict:
    return {
        "id": f"{r['inv_date'].isoformat()}|{r['warehouse_code']}|{sku_key(r['sku_name'])}",
        "inv_date": r["inv_date"].isoformat(),
        "warehouse_name": r["warehouse_name"],
        "sku_name": r["sku_name"],
        "quantity": r["quantity"],
        "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
        "edited": False,
    }


def _no_data(db, q, warehouses: Optional[str]) -> list:
    """Warehouses named in the filter that have no stock for the searched dates (for the screen's message)."""
    wl = sorted({w.strip().upper() for w in (warehouses or "").split(",") if w.strip()})
    if not wl:
        return []
    have = {w for (w,) in q.with_entities(InventoryEntry.warehouse_code).distinct().all()}
    miss = [w for w in wl if w not in have]
    names = _wh_names(db, miss)
    return [{"code": w, "name": names.get(w) or ""} for w in miss]


@router.get("/entries")
def list_entries(
    date_from: date = Query(...),
    date_to: date = Query(...),
    warehouses: Optional[str] = Query(None, max_length=2000),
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
    q = _filtered(db, scope, date_from, date_to, warehouses, MAX_SEARCH_DAYS, active=not withdrawn)
    viewer = _as_viewer(scope, as_viewer)
    no_data = _no_data(db, q, warehouses)
    if viewer:
        allv = _viewer_rows(q, _wh_names(db))
        total_cases = sum(r["quantity"] for r in allv)
        part = allv[(page - 1) * page_size: page * page_size]
        return {"total": len(allv), "total_cases": total_cases, "page": page, "page_size": page_size,
                "results": [_viewer_out(r) for r in part], "no_data_warehouses": no_data}
    total, cases = q.with_entities(func.count(InventoryEntry.id),
                                   func.coalesce(func.sum(InventoryEntry.quantity), 0)).one()
    rows = q.order_by(InventoryEntry.inv_date.desc(), InventoryEntry.created_at.desc(), InventoryEntry.id.desc()) \
        .offset((page - 1) * page_size).limit(page_size).all()
    names = _wh_names(db, {r.warehouse_code for r in rows if not r.warehouse_name})
    return {
        "total": int(total or 0), "total_cases": int(cases or 0),
        "page": page, "page_size": page_size,
        "results": [_row(r, names, False) for r in rows],
        "no_data_warehouses": no_data,
    }


@router.get("/export")
def export_entries(
    request: Request,
    date_from: date = Query(...),
    date_to: date = Query(...),
    warehouses: Optional[str] = Query(None, max_length=2000),
    as_viewer: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: UsersMaster = Depends(get_current_user),
):
    block_phone_download(db, current_user, request, "Inventory export")
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    scope = user_scope(db, current_user)
    q = _filtered(db, scope, date_from, date_to, warehouses, MAX_EXPORT_DAYS)
    viewer = _as_viewer(scope, as_viewer)
    names = _wh_names(db)
    if viewer:
        heads = ["Date", "BIPL Warehouse Name", "SKU Name", "Cases/Jars", "Updated Date & Time"]
    else:
        heads = ["Date", "BIPL Warehouse Code", "BIPL Warehouse Name",
                 "SKU Name", "Cases/Jars", "Batch", "Mfg. Date", "Entered By", "Updated Date & Time"]

    def stamp(ca):
        if ca is not None and ca.tzinfo is None:
            ca = ca.replace(tzinfo=ZoneInfo("UTC"))
        return ca.astimezone(IST).strftime("%d/%m/%Y %H:%M") if ca else None
    try:
        wb = Workbook(); ws = wb.active; ws.title = "Inventory"
        ws.append(heads)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="0F6B46")
        if viewer:
            for r in _viewer_rows(q, names):
                ws.append([r["inv_date"].strftime("%d/%m/%Y"), r["warehouse_name"], r["sku_name"], r["quantity"],
                           stamp(r["updated_at"])])
        else:
            q = q.order_by(InventoryEntry.inv_date.desc(), InventoryEntry.created_at.desc())
            for e in q.yield_per(2000):
                whn = e.warehouse_name or names.get(e.warehouse_code, "")
                ws.append([e.inv_date.strftime("%d/%m/%Y"), e.warehouse_code, whn,
                           clean_sku_name(e.sku_name) or e.sku_code, e.quantity, e.product_batch_no,
                           e.mfg_date.strftime("%d/%m/%Y") if e.mfg_date else None, e.created_by,
                           stamp(e.updated_at or e.created_at)])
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


# ── Add-up check before Submit All ────────────────────────────────────────────
# The same SKU is often added several times a day, and the quantities add up. The screen asks first and
# shows what is already saved today and the total after adding; if the operator accepts, every line is
# saved as its own row and the audit trail gets a fixed sentence (see submit_batch). Batch plays no part.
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
        items.append((i, (g["inv_date"], g["warehouse_code"], sku_key(g["sku_name"])), g))
    if not items:
        return {"duplicates": []}
    q = db.query(InventoryEntry).filter(
        InventoryEntry.is_active.is_(True),
        InventoryEntry.inv_date.in_({date.fromisoformat(k[0]) for _, k, _ in items}),
        InventoryEntry.warehouse_code.in_({k[1] for _, k, _ in items}),
    ).order_by(InventoryEntry.created_at.desc(), InventoryEntry.id.desc())
    saved: dict = {}
    for e in q.all():       # same product = same clean name (items that differ only in rate are one product)
        saved.setdefault((e.inv_date.isoformat(), e.warehouse_code, sku_key(e.sku_name)), []).append(e)
    groups: dict = {}
    for i, k, g in items:
        groups.setdefault(k, []).append((i, g["quantity"]))
    out = []
    for i, k, g in items:
        sv = saved.get(k, [])
        same = [x for x, _ in groups[k] if x != i]
        if not sv and not same:
            continue
        saved_total = sum(e.quantity for e in sv)
        out.append({
            "index": i, "inv_date": g["inv_date"],
            "warehouse_code": g["warehouse_code"], "warehouse_name": g["warehouse_name"],
            "sku_name": g["sku_name"], "quantity": g["quantity"],
            "also_in_list": same,         # other line numbers of this submission with the same SKU
            "saved_total": saved_total,   # cases/jars already saved today for this warehouse + SKU
            "total_after": saved_total + sum(qq for _, qq in groups[k]),   # after every line of this SKU in the list
            "saved": [{"id": e.id, "quantity": e.quantity, "created_by": e.created_by,
                       "created_at": e.created_at.isoformat() if e.created_at else None} for e in sv[:5]],
        })
    return {"duplicates": out}


# ── Edit / withdraw a saved line, with history (30 Nov 2026) ──────────────────
HISTORY_LABELS = {
    "inv_date": "Date", "warehouse_code": "BIPL warehouse", "sku_code": "SKU",
    "quantity": "Cases/Jars", "product_batch_no": "Batch", "mfg_date": "Mfg. date", "is_active": "Active",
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


def _warehouse_active_entry(db: Session, current_user: UsersMaster, entry_id: int):
    """A saved line the operator may change: an active line of a warehouse assigned to him, dated today (older lines are locked)."""
    scope = user_scope(db, current_user)
    if scope["kind"] != "operator":
        raise HTTPException(status_code=403, detail="Only Bisleri Inventory Operators can change saved lines")
    e = db.query(InventoryEntry).filter(InventoryEntry.id == entry_id).first()
    if not e or not e.is_active:
        raise HTTPException(status_code=404, detail="Line not found (it may already be withdrawn)")
    if e.warehouse_code not in scope["warehouses"]:
        raise HTTPException(status_code=403, detail="This line belongs to a warehouse that is not assigned to you")
    if e.inv_date != _today():
        raise HTTPException(status_code=403, detail="Only today's lines can be edited or withdrawn. Older lines are locked.")
    return scope, e


class EntryEdit(BaseModel):
    reason: str
    inv_date: Optional[str] = None
    warehouse_code: Optional[str] = None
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
    scope, e = _warehouse_active_entry(db, current_user, entry_id)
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
                raise ValueError("The date of a saved line cannot be changed")
        wh = e.warehouse_code
        want_wh = (payload.warehouse_code or "").strip().upper() if "warehouse_code" in sent else wh
        if want_wh != wh:
            wh = checker.wh(want_wh)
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

    old = {"inv_date": e.inv_date, "warehouse_code": e.warehouse_code,
           "sku_code": e.sku_code, "quantity": e.quantity, "product_batch_no": e.product_batch_no,
           "mfg_date": e.mfg_date}
    new = {"inv_date": new_date, "warehouse_code": wh, "sku_code": sku_code,
           "quantity": qty, "product_batch_no": batch, "mfg_date": mfg}
    changes = [(f, _hv(old[f]), _hv(new[f])) for f in new if _hv(old[f]) != _hv(new[f])]
    if not changes:
        raise HTTPException(status_code=400, detail="Nothing was changed")
    if not payload.allow_duplicate and any(f in ("inv_date", "warehouse_code", "sku_code") for f, _, _ in changes):
        twins = [t for t in db.query(InventoryEntry).filter(
            InventoryEntry.is_active.is_(True), InventoryEntry.id != e.id, InventoryEntry.inv_date == new_date,
            InventoryEntry.warehouse_code == wh,
        ).all() if sku_key(t.sku_name) == sku_key(sku_name)]
        if twins:
            raise HTTPException(status_code=409, detail={
                "message": "A line for the same date, warehouse and SKU is already saved. Saving this change adds the quantities up.",
                "duplicates": [{"id": t.id, "quantity": t.quantity, "created_by": t.created_by} for t in twins[:5]],
            })
    try:
        ref = str(uuid.uuid4())
        for f, o, n in changes:
            db.add(InventoryEntryHistory(entry_id=e.id, change_ref=ref, action="edit", field_name=f,
                                         old_value=o, new_value=n, reason=reason, changed_by=current_user.username))
        e.inv_date, e.warehouse_code = new_date, wh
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
            "entry": _row(e, _wh_names(db, [e.warehouse_code]), False)}


@router.post("/entries/{entry_id}/withdraw")
def withdraw_entry(entry_id: int, payload: EntryWithdraw, db: Session = Depends(get_db),
                   current_user: UsersMaster = Depends(get_current_user)):
    """Withdraw a saved line: it stays in the database and its history, but is left out of
    every view, total and export."""
    _, e = _warehouse_active_entry(db, current_user, entry_id)
    reason = _need_reason(payload.reason)
    try:
        db.add(InventoryEntryHistory(entry_id=e.id, change_ref=str(uuid.uuid4()), action="withdraw",
                                     field_name="is_active", old_value="true", new_value="false",
                                     reason=reason, changed_by=current_user.username))
        e.is_active = False
        e.updated_by, e.updated_at = current_user.username, func.now()
        audit(db, current_user.username, "inventory_line_withdrawn", None,
              {"summary": f"line {e.id}: {e.inv_date.isoformat()} {e.warehouse_code} {clean_sku_name(e.sku_name) or e.sku_code} — {e.quantity} cases/jars",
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
    if not e or (scope["warehouses"] is not None and e.warehouse_code not in scope["warehouses"]):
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
    # the same SKU saved earlier the same day for this warehouse: this line was ADDED to it
    earlier = [t for t in db.query(InventoryEntry).filter(
        InventoryEntry.is_active.is_(True), InventoryEntry.inv_date == e.inv_date,
        InventoryEntry.warehouse_code == e.warehouse_code, InventoryEntry.id < e.id,
    ).all() if sku_key(t.sku_name) == sku_key(e.sku_name)]
    note = None
    if earlier:
        before = sum(t.quantity for t in earlier)
        note = (f"Added {e.quantity} cases/jars to {before} already saved earlier that day. "
                f"Total then: {before + e.quantity}.")
    return {
        "entry": _row(e, _wh_names(db, [e.warehouse_code]), False),
        "created_by": e.created_by, "created_at": e.created_at.isoformat() if e.created_at else None,
        "added_note": note,
        "events": list(events.values()),
    }


# ── Cases by SKU (stock held on ONE date) ─────────────────────────────────────
@router.get("/sku-summary")
def sku_summary(
    date_from: date = Query(...),
    date_to: date = Query(...),
    on_date: Optional[date] = Query(None),
    warehouses: Optional[str] = Query(None, max_length=2000),
    as_viewer: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: UsersMaster = Depends(get_current_user),
):
    """Cases/Jars per SKU for the current filters on one date. Stock is held on a date, so days are
    never added together: the date defaults to the latest date in the search."""
    scope = user_scope(db, current_user)
    q = _filtered(db, scope, date_from, date_to, warehouses, MAX_SEARCH_DAYS)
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
