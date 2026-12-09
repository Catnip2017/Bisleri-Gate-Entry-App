# app/routers/security.py - IT Admin: Security Settings, dormant-account
# alerts, audit trail and the Users access Excel (26 Nov 2026).
#
# Settings / alerts / audit need migration b9e4d2a7c1f5; until it is applied
# those endpoints answer 503 with a plain message. The Users access Excel
# works on any database.
import io
from datetime import date, datetime, timedelta
from typing import List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.utils.excel_safe import neutralize_formulas
from app.auth import get_current_user
from app.config import settings as app_settings
from app.database import get_db
from app.models import UsersMaster
from app.models.gate_pass import UserGatePassLocation
from app.models.security import AuditLog, SecurityAlert
from app.services import security as sec
from app.utils.roles import normalize_roles, INVENTORY_OPERATOR, INVENTORY_VIEWER

router = APIRouter(prefix="/security", tags=["Security (IT Admin)"])
IST = ZoneInfo("Asia/Kolkata")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

ACTION_LABELS = {
    "user_created": "User created",
    "access_changed": "Access changed",
    "user_deactivated": "User disabled",
    "user_activated": "User enabled",
    "user_deleted": "User deleted",
    "password_reset": "Password reset",
    "details_changed": "Details changed",
    "inventory_access_changed": "Inventory access changed",
    "inventory_mapping_changed": "Warehouse/store mapping changed",
    "login_failed": "Failed login",
    "login_blocked": "Login blocked (too many failed attempts)",
    "user_auto_disabled": "User auto-disabled (inactive)",
    "data_exported": "Data downloaded",
    "download_blocked": "Download blocked (phone)",
    "audit_reviewed": "Audit trail reviewed",
    "access_review_recorded": "Access review recorded",
    "alert_check_run": "Alert check run manually",
    "manual_sync_run": "Manual data sync run",
    "gate_pass_force_closed": "Gate pass force-closed",
    "inventory_line_edited": "Inventory line edited",
    "inventory_line_withdrawn": "Inventory line withdrawn",
    "copacker_setup_changed": "Co-Packer setup changed",
    "settings_changed": "Security settings changed",
    "alert_dismissed": "Alert dismissed",
    "dormant_check": "Nightly alert check",
    "password_change_required": "Asked to set a new password",
    "password_changed": "Password changed (by user)",
    "password_change_failed": "Password change failed",
    "view_as_started": "View as user started",
    "view_as_ended": "View as user ended",
}


def _admin(user: UsersMaster):
    if "itadmin" not in normalize_roles(user.role):
        raise HTTPException(status_code=403, detail="Only IT Admins can open Security")


def _ready(db: Session):
    if not sec.security_ready(db):
        raise HTTPException(status_code=503, detail="Security features are not set up on this database yet "
                            "(run 'alembic upgrade b9e4d2a7c1f5' on the backend).")


def _ist(dt) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    return dt.astimezone(IST).strftime("%d/%m/%Y %H:%M")


def _email_configured() -> bool:
    return all([app_settings.GRAPH_TENANT_ID, app_settings.GRAPH_CLIENT_ID,
                app_settings.GRAPH_CLIENT_SECRET, app_settings.ALERT_SENDER_MAILBOX])


# ── Settings ─────────────────────────────────────────────────────────────────
class SettingsIn(BaseModel):
    inactive_days: int
    warning_days: int
    never_used_days: int
    alerts_enabled: bool = True
    alert_inapp: bool = True
    alert_email: bool = False
    alert_emails: str = ""
    exempt_users: str = ""
    auto_disable: bool = False
    reason: Optional[str] = None


@router.get("/settings")
def get_security_settings(db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    _admin(current_user)
    _ready(db)
    hist = db.query(AuditLog).filter(AuditLog.action == "settings_changed") \
        .order_by(AuditLog.created_at.desc()).limit(20).all()
    return {
        "values": sec.typed_settings(db),
        "labels": sec.LABELS,
        "email_configured": _email_configured(),
        "sender": app_settings.ALERT_SENDER_MAILBOX or None,
        "history": [{"at": h.created_at.isoformat() if h.created_at else None, "by": h.actor,
                     "changes": (h.details or {}).get("changes", {}), "reason": h.reason} for h in hist],
    }


@router.put("/settings")
def put_security_settings(payload: SettingsIn, request: Request, db: Session = Depends(get_db),
                          current_user: UsersMaster = Depends(get_current_user)):
    _admin(current_user)
    _ready(db)
    data = payload.model_dump()
    err = sec.validate_settings(data)
    if err:
        raise HTTPException(status_code=400, detail=err)
    known = {u for (u,) in db.query(UsersMaster.username).all()}
    exempt = [u.strip() for u in payload.exempt_users.split(",") if u.strip()]
    unknown = [u for u in exempt if u not in known]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown user(s) in exemptions: {', '.join(unknown)}")
    if payload.alert_email and not [e for e in payload.alert_emails.split(",") if e.strip()]:
        raise HTTPException(status_code=400, detail="Add at least one recipient to send alert emails.")
    sec.save_settings(db, data, current_user.username, payload.reason, sec.client_ip(request))
    return get_security_settings(db, current_user)


# ── Alerts ───────────────────────────────────────────────────────────────────
def _alert_row(a: SecurityAlert, names: dict) -> dict:
    u = names.get(a.username) or {}
    return {"id": a.id, "username": a.username, "name": u.get("name", ""), "role": u.get("role"),
            "is_active": u.get("is_active", True), "exists": a.username in names,
            "kind": a.kind, "days": a.days, "message": a.message, "status": a.status,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "handled_by": a.handled_by, "handled_at": a.handled_at.isoformat() if a.handled_at else None,
            "emailed": a.emailed_at is not None}


def _user_names(db: Session, usernames) -> dict:
    rows = db.query(UsersMaster.username, UsersMaster.first_name, UsersMaster.last_name, UsersMaster.role,
                    UsersMaster.is_active).filter(UsersMaster.username.in_(list(usernames) or [""])).all()
    return {u: {"name": f"{f or ''} {l or ''}".strip(), "role": r, "is_active": a is not False}
            for (u, f, l, r, a) in rows}


@router.get("/alerts")
def list_alerts(status: str = Query("open", pattern="^(open|dismissed|resolved|all)$"),
                db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    _admin(current_user)
    if not sec.security_ready(db):
        return {"ready": False, "alerts": [], "open_count": 0}
    q = db.query(SecurityAlert)
    if status != "all":
        q = q.filter(SecurityAlert.status == status)
    rows = q.order_by(SecurityAlert.created_at.desc()).limit(500).all()
    names = _user_names(db, {a.username for a in rows})
    open_count = db.query(SecurityAlert).filter(SecurityAlert.status == "open").count()
    inapp = sec.typed_settings(db)["alert_inapp"]
    return {"ready": True, "inapp": inapp, "open_count": open_count, "alerts": [_alert_row(a, names) for a in rows]}


class DismissIn(BaseModel):
    reason: Optional[str] = None


@router.post("/alerts/{alert_id}/dismiss")
def dismiss_alert(alert_id: int, payload: DismissIn, request: Request, db: Session = Depends(get_db),
                  current_user: UsersMaster = Depends(get_current_user)):
    _admin(current_user)
    _ready(db)
    a = db.query(SecurityAlert).filter(SecurityAlert.id == alert_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Alert not found")
    if a.status != "open":
        raise HTTPException(status_code=400, detail="This alert is already closed")
    a.status, a.handled_by, a.handled_at = "dismissed", current_user.username, datetime.now(IST)
    sec.audit(db, current_user.username, "alert_dismissed", a.username, {"kind": a.kind, "days": a.days},
              payload.reason, sec.client_ip(request))
    db.commit()
    return {"ok": True}


@router.post("/alerts/run-now")
def run_check_now(request: Request, db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    """Same as the nightly job (no email from a manual run). Never disables anyone."""
    _admin(current_user)
    _ready(db)
    res = sec.run_dormant_check(db, send_email=False)
    sec.audit_event(db, current_user.username, "alert_check_run", None,
                    {"summary": ", ".join(f"{k}: {v}" for k, v in res.items())})
    return res


# ── Audit trail ──────────────────────────────────────────────────────────────
def _audit_query(db, username, action, date_from, date_to, q):
    query = db.query(AuditLog)
    if username:
        query = query.filter(or_(AuditLog.target_user == username, AuditLog.actor == username))
    if action:
        query = query.filter(AuditLog.action.in_([a.strip() for a in action.split(",") if a.strip()]))
    if date_from:
        query = query.filter(AuditLog.created_at >= datetime.combine(date_from, datetime.min.time(), IST))
    if date_to:
        query = query.filter(AuditLog.created_at < datetime.combine(date_to + timedelta(days=1),
                                                                    datetime.min.time(), IST))
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(or_(AuditLog.target_user.ilike(like), AuditLog.actor.ilike(like),
                                 AuditLog.reason.ilike(like)))
    return query


def _describe(a: AuditLog) -> str:
    d = a.details or {}
    if a.action in ("access_changed", "details_changed", "inventory_access_changed", "inventory_mapping_changed", "settings_changed"):
        parts = []
        for k, ch in (d.get("changes") or {}).items():
            fr, to = ch.get("from"), ch.get("to")
            fr = ", ".join(fr) if isinstance(fr, list) else fr
            to = ", ".join(to) if isinstance(to, list) else to
            parts.append(f"{k.replace('_', ' ')}: {fr if fr not in (None, '') else '—'} → {to if to not in (None, '') else '—'}")
        return "; ".join(parts)
    if a.action == "user_created":
        af = d.get("after") or {}
        return f"role: {af.get('role')}" + (f"; warehouse: {af['warehouse_code']}" if af.get("warehouse_code") else "")
    if a.action == "user_deleted":
        bf = d.get("before") or {}
        return f"{bf.get('name') or ''} ({bf.get('role')})".strip()
    if a.action in ("password_change_required", "password_change_failed"):
        return d.get("why", "")
    if a.action == "password_changed":
        return "new password set by the user" + (" (was old format)" if d.get("from_old_format") else "")
    if a.action in ("view_as_started", "view_as_ended"):
        return f"IT Admin {a.actor} previewing {a.target_user}'s pages (read-only)"
    if a.action == "login_failed":
        return d.get("why", "") + (f" ('{d['username_tried']}')" if d.get("username_tried") else "")
    if a.action == "user_auto_disabled":
        return f"not used for {d.get('days')} days (limit {d.get('limit')})"
    if a.action in ("data_exported", "download_blocked"):
        f = d.get("filters") or {}
        parts = [d.get("what") or ""]
        if d.get("rows") is not None:
            parts.append(f"{d['rows']:,} row(s)")
        if d.get("file"):
            parts.append(d["file"])
        if f:
            parts.append("filters: " + ", ".join(f"{k}={v}" for k, v in f.items()))
        parts.append(f"from a {d.get('device', 'computer')}")
        if d.get("view_as_by"):
            parts.append(f"(View as user by {d['view_as_by']})")
        return " · ".join(p for p in parts if p)
    if a.action == "audit_reviewed":
        return f"period {d.get('from')} to {d.get('to')}, {d.get('entries', 0):,} entries"
    if a.action == "access_review_recorded":
        return (f"{d.get('label') or ''}: {d.get('users_reviewed', 0)} users reviewed, "
                f"{d.get('accesses_removed', 0)} access(es) removed" + (f", file {d['file']}" if d.get("file") else "")).strip(": ")
    if a.action in ("gate_pass_force_closed", "inventory_line_edited", "inventory_line_withdrawn",
                    "copacker_setup_changed", "manual_sync_run", "alert_check_run"):
        return d.get("summary", "")
    if a.action == "login_blocked":
        return f"locked for {d.get('minutes_left', '?')} more min" + (f" ('{d['username_tried']}')" if d.get("username_tried") else "")
    if a.action == "dormant_check":
        return f"{d.get('new', 0)} new, {d.get('open', 0)} open, {d.get('resolved', 0)} resolved" + \
            (", emailed" if d.get("emailed") else "")
    if a.action == "alert_dismissed":
        return f"{(d.get('kind') or '').replace('_', ' ')} ({d.get('days')} days)"
    return ""


def _audit_row(a: AuditLog) -> dict:
    return {"id": a.id, "at": a.created_at.isoformat() if a.created_at else None, "actor": a.actor or "system",
            "action": a.action, "action_label": ACTION_LABELS.get(a.action, a.action),
            "target_user": a.target_user, "detail": _describe(a), "reason": a.reason, "ip": a.ip}


@router.get("/audit")
def list_audit(
    username: Optional[str] = Query(None, max_length=50),
    action: Optional[str] = Query(None, max_length=300),
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    q: Optional[str] = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: UsersMaster = Depends(get_current_user),
):
    _admin(current_user)
    if not sec.security_ready(db):
        return {"ready": False, "total": 0, "results": [], "actions": ACTION_LABELS}
    query = _audit_query(db, username, action, date_from, date_to, q)
    total = query.count()
    rows = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()) \
        .offset((page - 1) * page_size).limit(page_size).all()
    return {"ready": True, "total": total, "page": page, "page_size": page_size,
            "results": [_audit_row(a) for a in rows], "actions": ACTION_LABELS}


@router.get("/audit/export")
def export_audit(
    request: Request,
    username: Optional[str] = Query(None, max_length=50),
    action: Optional[str] = Query(None, max_length=300),
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    q: Optional[str] = Query(None, max_length=100),
    db: Session = Depends(get_db),
    current_user: UsersMaster = Depends(get_current_user),
):
    _admin(current_user)
    _ready(db)
    sec.block_phone_download(db, current_user, request, "Audit trail")
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    query = _audit_query(db, username, action, date_from, date_to, q) \
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(100000)
    wb = Workbook(); ws = wb.active; ws.title = "Audit trail"
    heads = ["Date & Time (IST)", "Done by", "Action", "User", "What changed", "Reason", "IP address"]
    ws.append(heads)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="0F6B46")
    for a in query.yield_per(2000):
        r = _audit_row(a)
        ws.append([_ist(a.created_at), r["actor"], r["action_label"], r["target_user"], r["detail"], r["reason"], r["ip"]])
    for col, w in zip("ABCDEFG", [18, 16, 24, 18, 80, 30, 16]):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"; ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO(); neutralize_formulas(wb); wb.save(buf); buf.seek(0)
    name = f"Audit_Trail{('_' + username) if username else ''}_{date.today().isoformat()}.xlsx"
    sec.log_download(db, current_user, request, "Audit trail", dict(request.query_params), ws.max_row - 1, name)
    return StreamingResponse(buf, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ── Users access Excel (replaces access-review campaigns) ────────────────────
class UsersExportIn(BaseModel):
    usernames: Optional[List[str]] = None     # None = every user; else just these (the filtered list)


def _inventory_maps(db: Session):
    """Inventory portal mapping per user, if those tables exist.
    Returns (operator warehouses, operator stores derived from the warehouse/store
    mapping, viewer store)."""
    try:
        from app.models.inventory import InventoryOperatorWarehouse, InventoryViewerStore, WarehouseStoreMapping
        wh, vw, st = {}, {}, {}
        by_wh = {}
        for w, s in db.query(WarehouseStoreMapping.warehouse_code, WarehouseStoreMapping.store_code).all():
            by_wh.setdefault(w, set()).add(s)
        for u, w in db.query(InventoryOperatorWarehouse.username, InventoryOperatorWarehouse.warehouse_code).all():
            wh.setdefault(u, []).append(w)
            vw.setdefault(u, set()).update(by_wh.get(w, set()))
        for u, s in db.query(InventoryViewerStore.username, InventoryViewerStore.store_code).all():
            st[u] = s
        return wh, {u: sorted(v) for u, v in vw.items()}, st
    except Exception:  # noqa: BLE001 — tables not created yet
        db.rollback()
        return {}, {}, {}


@router.post("/users-access/export")
def export_users_access(payload: UsersExportIn, request: Request, db: Session = Depends(get_db),
                        current_user: UsersMaster = Depends(get_current_user)):
    _admin(current_user)
    sec.block_phone_download(db, current_user, request, "Users and access")
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    q = db.query(UsersMaster)
    if payload.usernames is not None:
        q = q.filter(UsersMaster.username.in_(payload.usernames or [""]))
    users = q.order_by(UsersMaster.first_name, UsersMaster.last_name, UsersMaster.username).all()
    gp = {}
    for u, c, d in db.query(UserGatePassLocation.username, UserGatePassLocation.location_code,
                            UserGatePassLocation.is_default).all():
        gp.setdefault(u, []).append(f"{c}{' (default)' if d else ''}")
    inv_wh, inv_vw, inv_st = ({}, {}, {})
    if any({INVENTORY_OPERATOR, INVENTORY_VIEWER} & set(normalize_roles(u.role)) for u in users):
        inv_wh, inv_vw, inv_st = _inventory_maps(db)
    pw = {}
    if sec.password_ready(db):
        pw = {u: ("Not checked yet" if ok is None else "OK" if ok else "Needs update")
              for (u, ok) in db.query(UsersMaster.username, UsersMaster.password_policy_ok).all()}
    seen = {}
    if sec.security_ready(db):
        for u, c, s in db.query(UsersMaster.username, UsersMaster.created_at, UsersMaster.last_seen_at).all():
            seen[u] = (c, s)

    wb = Workbook(); ws = wb.active; ws.title = "Users and access"
    heads = ["Username", "First name", "Last name", "Role(s)", "Status", "Warehouse", "Site", "Department",
             "Gate Pass locations", "Co Packer location", "Inventory warehouses", "Inventory stores (operator, from mapping)",
             "Inventory store (viewer)", "Email", "Mobile", "Last login", "Last seen", "Created", "Password"]
    ws.append(heads)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="0F6B46")

    def fmt(d):
        return d.strftime("%d/%m/%Y %H:%M") if d else None

    for u in users:
        c, s = seen.get(u.username, (None, None))
        ws.append([
            u.username, u.first_name, u.last_name, u.role,
            "Disabled" if u.is_active is False else "Active",
            f"{u.warehouse_code} · {u.warehouse_name}" if u.warehouse_code else None, u.site_code, u.department,
            ", ".join(sorted(gp.get(u.username, []))) or (u.gate_pass_location or None), u.copacker_location,
            # operators are assigned no warehouses (8 Dec 2026): they use every warehouse; old assignments are ignored
            "All warehouses" if INVENTORY_OPERATOR in set(normalize_roles(u.role)) else None,
            None, inv_st.get(u.username),
            u.email, u.phone_number, fmt(u.last_login), fmt(s), fmt(c), pw.get(u.username),
        ])
    widths = [16, 14, 14, 30, 10, 28, 8, 14, 28, 18, 22, 22, 14, 26, 12, 16, 16, 16, 16]
    for i, w in enumerate(widths, start=1):
        from openpyxl.utils import get_column_letter
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
    info = wb.create_sheet("About")
    info.append([f"Downloaded by {current_user.username} on {datetime.now(IST).strftime('%d/%m/%Y %H:%M')} IST"])
    info.append([f"{len(users)} user(s)" + (" — filtered list" if payload.usernames is not None else " — all users")])
    buf = io.BytesIO(); neutralize_formulas(wb); wb.save(buf); buf.seek(0)
    tag = users[0].username if payload.usernames is not None and len(users) == 1 else "Users"
    name = f"{tag}_Access_{date.today().isoformat()}.xlsx"
    sec.log_download(db, current_user, request, "Users and access", {"scope": "all users" if payload.usernames is None else f"{len(payload.usernames)} selected"}, len(users), name)
    return StreamingResponse(buf, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ── View as user (27 Nov 2026) ────────────────────────────────────────────────
# An IT Admin opens another user's pages exactly as that user sees them. The
# preview token carries "va" = the admin; app.auth.get_current_user refuses
# every change made with it (server-side, not just hidden buttons). It lasts
# 30 minutes. Start and end are written to the audit trail.
# ── Audit review records (audit point 3, Dec 2026) ────────────────────────────
# A reviewer marks a period of the audit trail as reviewed. Stored as an audit_log row
# ("Audit trail reviewed") - the evidence the auditor asks for. No database change.
class AuditReviewIn(BaseModel):
    period_from: date
    period_to: date
    notes: Optional[str] = None


def _period_count(db: Session, d1: date, d2: date) -> int:
    start = datetime.combine(d1, datetime.min.time(), IST)
    end = datetime.combine(d2 + timedelta(days=1), datetime.min.time(), IST)
    return db.query(AuditLog).filter(AuditLog.created_at >= start, AuditLog.created_at < end,
                                     AuditLog.action != "audit_reviewed").count()


@router.get("/audit/reviews")
def list_audit_reviews(db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    _admin(current_user)
    _ready(db)
    rows = db.query(AuditLog).filter(AuditLog.action == "audit_reviewed") \
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(100).all()
    reviews = [{"id": a.id, "at": a.created_at.isoformat() if a.created_at else None, "by": a.actor,
                "from": (a.details or {}).get("from"), "to": (a.details or {}).get("to"),
                "entries": (a.details or {}).get("entries", 0), "notes": a.reason} for a in rows]
    today = datetime.now(IST).date()
    if reviews and reviews[0]["to"]:
        start = date.fromisoformat(reviews[0]["to"]) + timedelta(days=1)
    else:
        first = db.query(AuditLog.created_at).order_by(AuditLog.created_at.asc()).first()
        start = (first[0].astimezone(IST).date() if first and first[0] and first[0].tzinfo
                 else (first[0].date() if first and first[0] else today))
    start = min(start, today)
    return {"reviews": reviews, "suggested_from": start.isoformat(), "suggested_to": today.isoformat(),
            "not_reviewed_entries": _period_count(db, start, today)}


@router.post("/audit/reviews")
def add_audit_review(payload: AuditReviewIn, request: Request, db: Session = Depends(get_db),
                     current_user: UsersMaster = Depends(get_current_user)):
    _admin(current_user)
    _ready(db)
    if payload.period_from > payload.period_to:
        raise HTTPException(status_code=400, detail="'From' date is after 'To' date")
    if payload.period_to > datetime.now(IST).date():
        raise HTTPException(status_code=400, detail="The period cannot end in the future")
    notes = (payload.notes or "").strip()[:500] or None
    n = _period_count(db, payload.period_from, payload.period_to)
    sec.audit(db, current_user.username, "audit_reviewed", None,
              {"from": payload.period_from.isoformat(), "to": payload.period_to.isoformat(), "entries": n},
              notes, sec.client_ip(request))
    db.commit()
    return {"ok": True, "entries": n}


# ── Access review records (audit point 4, Dec 2026) ───────────────────────────
# Quarterly: export "Users and access", department heads mark keep / remove, IT removes
# access in User Management, then the IT Admin records the review here (audit_log row).
class AccessReviewIn(BaseModel):
    label: str                      # e.g. "Q4 2026"
    users_reviewed: int
    accesses_removed: int = 0
    file_name: Optional[str] = None
    notes: Optional[str] = None


@router.get("/access-reviews")
def list_access_reviews(db: Session = Depends(get_db), current_user: UsersMaster = Depends(get_current_user)):
    _admin(current_user)
    _ready(db)
    rows = db.query(AuditLog).filter(AuditLog.action == "access_review_recorded") \
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(100).all()
    last = None
    for a in db.query(AuditLog).filter(AuditLog.action == "data_exported") \
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(200).all():
        d = a.details or {}
        if d.get("what") == "Users and access" and (d.get("filters") or {}).get("scope") == "all users":
            last = {"at": a.created_at.isoformat() if a.created_at else None, "by": a.actor,
                    "rows": d.get("rows"), "file": d.get("file")}
            break
    return {"reviews": [{"id": a.id, "at": a.created_at.isoformat() if a.created_at else None, "by": a.actor,
                         **{k: (a.details or {}).get(k) for k in ("label", "users_reviewed", "accesses_removed", "file")},
                         "notes": a.reason} for a in rows],
            "last_full_export": last}


@router.post("/access-reviews")
def add_access_review(payload: AccessReviewIn, request: Request, db: Session = Depends(get_db),
                      current_user: UsersMaster = Depends(get_current_user)):
    _admin(current_user)
    _ready(db)
    label = (payload.label or "").strip()[:50]
    if not label:
        raise HTTPException(status_code=400, detail="Give the review a name, e.g. Q4 2026")
    if payload.users_reviewed < 1 or payload.accesses_removed < 0 or payload.accesses_removed > 100000:
        raise HTTPException(status_code=400, detail="Users reviewed must be 1 or more, accesses removed 0 or more")
    sec.audit(db, current_user.username, "access_review_recorded", None,
              {"label": label, "users_reviewed": payload.users_reviewed, "accesses_removed": payload.accesses_removed,
               "file": (payload.file_name or "").strip()[:200] or None},
              (payload.notes or "").strip()[:500] or None, sec.client_ip(request))
    db.commit()
    return {"ok": True}


@router.post("/view-as/end")
def end_view_as(request: Request, db: Session = Depends(get_db),
                current_user: UsersMaster = Depends(get_current_user)):
    by = getattr(current_user, "view_as_by", None)
    if by:
        sec.audit_now(db, by, "view_as_ended", current_user.username, None, None, sec.client_ip(request))
    return {"ok": True}


@router.post("/view-as/{username}")
def start_view_as(username: str, request: Request, db: Session = Depends(get_db),
                  current_user: UsersMaster = Depends(get_current_user)):
    from datetime import timedelta as _td
    from app.auth import make_token, VIEW_AS_MINUTES
    if getattr(current_user, "view_as_by", None):
        raise HTTPException(status_code=400, detail="End the current preview first")
    _admin(current_user)
    target = db.query(UsersMaster).filter(UsersMaster.username == username).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.username == current_user.username:
        raise HTTPException(status_code=400, detail="That is your own account")
    if "itadmin" in normalize_roles(target.role):
        raise HTTPException(status_code=403, detail="IT Admin accounts cannot be previewed")
    if target.is_active is False:
        raise HTTPException(status_code=400, detail="This account is disabled — enable it first to preview it")
    if not normalize_roles(target.role):
        raise HTTPException(status_code=400, detail="This user has no role, so there is nothing to preview")
    sec.audit(db, current_user.username, "view_as_started", target.username, None, None, sec.client_ip(request))
    db.commit()
    token = make_token(target, expires_delta=_td(minutes=VIEW_AS_MINUTES), va=current_user.username)
    return {"access_token": token, "token_type": "bearer", "minutes": VIEW_AS_MINUTES,
            "username": target.username,
            "name": f"{target.first_name or ''} {target.last_name or ''}".strip() or target.username}
