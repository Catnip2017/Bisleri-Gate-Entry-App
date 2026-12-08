# tests/test_audit_controls.py - controls built for the client's audit observations (Dec 2026):
#   2 auto-disable of inactive accounts (switch, off by default)
#   3 download logging, admin-change logging, "Mark as reviewed"
#   4 "Record access review"
#   5 phones: no downloads, 30-minute idle / 2-hour sessions
import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt

import app.auth as auth_core
from app.auth import get_current_user, get_password_hash
from app.config import settings
from app.database import Base, get_db
from app.models import UsersMaster, LocationMaster, ItemMaster, BlinkitStoreMaster, WarehouseStoreMapping
from app.models.security import AuditLog
from app.routers import auth as auth_module
from app.routers import inventory as inv
from app.routers import security as security_module
from app.services import security as sec
from app.services.inventory_access import set_access
from tests.conftest import TestingSession, engine

PHONE = {"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"}
PC = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36"}


@pytest.fixture()
def env():
    sec._reset_ready_cache()
    sec._seen_cache.clear()
    Base.metadata.create_all(engine)
    db = TestingSession()
    sec.security_ready(db)
    old = datetime.now() - timedelta(days=120)
    db.add_all([
        LocationMaster(warehouse_code="WH1", warehouse_name="Mumbai DC"),
        ItemMaster(Item_number="SKU1", Product_name="Bisleri 1L x 12"),
        BlinkitStoreMaster(store_code="C100", store_name="Blinkit Andheri"),
        UsersMaster(username="adm", first_name="A", last_name="Dm", role="IT Admin", password=get_password_hash("Secret@1"),
                    phone_number="9000000001", last_login=old),
        UsersMaster(username="op1", first_name="Op", last_name="One", role="Bisleri Inventory Operator",
                    password=get_password_hash("Secret@1"), phone_number="9000000002"),
        UsersMaster(username="idle1", first_name="Idle", last_name="One", role="Security Guard", last_login=old),
        UsersMaster(username="idle2", first_name="Idle", last_name="Two", role="Security Guard", last_login=old),
        UsersMaster(username="fresh", first_name="Fresh", last_name="One", role="Security Guard", last_login=datetime.now()),
        UsersMaster(username="never", first_name="Never", last_name="Used", role="Security Guard",
                    created_at=datetime.now() - timedelta(days=200)),
    ])
    db.flush()
    db.add(WarehouseStoreMapping(warehouse_code="WH1", store_code="C100"))
    db.flush()
    set_access(db, "op1", "bisleriinventoryoperator", ["WH1"], None)
    db.commit()
    app = FastAPI()
    for r in (auth_module.router, security_module.router, inv.router):
        app.include_router(r)

    def _db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = _db
    state = {"user": None}
    app.dependency_overrides[get_current_user] = lambda: state["user"]
    client = TestClient(app)

    def as_(u):
        state["user"] = db.query(UsersMaster).get(u)
        return client
    yield as_, db, app
    db.close()
    Base.metadata.drop_all(bind=engine)
    sec._reset_ready_cache()


def _actions(db, action):
    db.expire_all()
    return db.query(AuditLog).filter(AuditLog.action == action).order_by(AuditLog.id).all()


# ── 2. auto-disable ──────────────────────────────────────────────────────────
def test_auto_disable_off_by_default_then_on(env):
    as_, db, _ = env
    assert sec.typed_settings(db)["auto_disable"] is False
    sec.run_dormant_check(db, send_email=False)
    db.expire_all()
    assert db.query(UsersMaster).get("idle1").is_active is not False          # off: alerts only
    sec.save_settings(db, {"auto_disable": True, "exempt_users": "idle2"}, "adm")
    # an IT Admin re-enabled ... nobody yet; run the check
    res = sec.run_dormant_check(db, send_email=False)
    db.expire_all()
    u = {x.username: x.is_active for x in db.query(UsersMaster).all()}
    assert u["idle1"] is False                     # disabled
    assert u["idle2"] is not False                 # exempt
    assert u["adm"] is not False                   # IT Admins are never auto-disabled
    assert u["never"] is not False and u["fresh"] is not False
    assert res["auto_disabled"] == 1
    rows = _actions(db, "user_auto_disabled")
    assert [r.target_user for r in rows] == ["idle1"] and rows[0].actor is None
    # re-enabled by an IT Admin -> fresh start, not disabled again the same night
    db.query(UsersMaster).get("idle1").is_active = True
    sec.audit(db, "adm", "user_activated", "idle1", {})
    db.commit()
    sec.run_dormant_check(db, send_email=False)
    db.expire_all()
    assert db.query(UsersMaster).get("idle1").is_active is True
    # the setting is accepted by the Security Settings API
    r = as_("adm").put("/security/settings", json={"inactive_days": 90, "warning_days": 75, "never_used_days": 30,
                                                    "auto_disable": False})
    assert r.status_code == 200 and r.json()["values"]["auto_disable"] is False


# ── 3 + 5. downloads: logged from a computer, refused on a phone ────────────
def test_downloads_logged_and_blocked_on_phones(env):
    as_, db, _ = env
    c = as_("op1")
    d = inv._today().isoformat()
    c.post("/inventory/batches", json={"lines": [{"inv_date": d, "store_code": "C100", "warehouse_code": "WH1",
                                                   "sku_code": "SKU1", "quantity": 5}]})
    r = c.get("/inventory/export", params={"date_from": d, "date_to": d}, headers=PC)
    assert r.status_code == 200
    log = _actions(db, "data_exported")[-1]
    assert log.actor == "op1" and log.details["what"] == "Inventory export" and log.details["rows"] == 1
    assert log.details["device"] == "computer" and log.details["filters"]["date_from"] == d
    r = c.get("/inventory/export", params={"date_from": d, "date_to": d}, headers=PHONE)
    assert r.status_code == 403 and "mobile phones" in r.json()["detail"]
    assert c.get("/inventory/template", headers=PHONE).status_code == 403
    blocked = _actions(db, "download_blocked")
    assert len(blocked) == 2 and blocked[0].details["what"] == "Inventory export"
    # admin exports too
    a = as_("adm")
    assert a.get("/security/audit/export", headers=PC).status_code == 200
    assert a.post("/security/users-access/export", json={"usernames": None}, headers=PC).status_code == 200
    whats = [x.details["what"] for x in _actions(db, "data_exported")]
    assert "Audit trail" in whats and "Users and access" in whats
    assert a.post("/security/users-access/export", json={"usernames": None}, headers=PHONE).status_code == 403
    # the audit trail shows them in plain words
    lst = a.get("/security/audit", params={"action": "data_exported"}).json()["results"]
    assert lst and "row(s)" in lst[0]["detail"] and "from a computer" in lst[0]["detail"]


def test_inventory_edit_and_withdraw_in_audit_trail(env):
    as_, db, _ = env
    c = as_("op1")
    d = inv._today().isoformat()
    c.post("/inventory/batches", json={"lines": [{"inv_date": d, "store_code": "C100", "warehouse_code": "WH1",
                                                   "sku_code": "SKU1", "quantity": 5}]})
    eid = c.get("/inventory/entries", params={"date_from": d, "date_to": d}).json()["results"][0]["id"]
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 7, "reason": "recount"}).status_code == 200
    assert c.post(f"/inventory/entries/{eid}/withdraw", json={"reason": "duplicate"}).status_code == 200
    e, w = _actions(db, "inventory_line_edited"), _actions(db, "inventory_line_withdrawn")
    assert len(e) == 1 and "5 → 7" in e[0].details["summary"] and e[0].reason == "recount"
    assert len(w) == 1 and w[0].reason == "duplicate"


# ── 3. Mark as reviewed ──────────────────────────────────────────────────────
def test_mark_audit_trail_as_reviewed(env):
    as_, db, _ = env
    a = as_("adm")
    sec.audit(db, "adm", "settings_changed", None, {"changes": {}})
    db.commit()
    g = a.get("/security/audit/reviews").json()
    assert g["reviews"] == [] and g["not_reviewed_entries"] >= 1
    # The server works in India time (IST); use the same 'today' so the test
    # does not fail between 18:30 and 24:00 UTC (fixed 7 Dec 2026).
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    assert a.post("/security/audit/reviews", json={"period_from": today.isoformat(), "period_to": (today - timedelta(days=1)).isoformat()}).status_code == 400
    assert a.post("/security/audit/reviews", json={"period_from": today.isoformat(), "period_to": (today + timedelta(days=1)).isoformat()}).status_code == 400
    r = a.post("/security/audit/reviews", json={"period_from": (today - timedelta(days=30)).isoformat(),
                                                "period_to": today.isoformat(), "notes": "all fine"})
    assert r.status_code == 200 and r.json()["entries"] >= 1
    g = a.get("/security/audit/reviews").json()
    assert g["reviews"][0]["by"] == "adm" and g["reviews"][0]["notes"] == "all fine"
    assert g["suggested_from"] == (today + timedelta(days=1)).isoformat() or g["suggested_from"] == today.isoformat()
    assert as_("op1").get("/security/audit/reviews").status_code == 403


# ── 4. Record access review ──────────────────────────────────────────────────
def test_record_access_review(env):
    as_, db, _ = env
    a = as_("adm")
    a.post("/security/users-access/export", json={"usernames": None}, headers=PC)
    g = a.get("/security/access-reviews").json()
    assert g["reviews"] == [] and g["last_full_export"]["rows"] == 6 and g["last_full_export"]["file"].startswith("Users")
    assert a.post("/security/access-reviews", json={"label": "", "users_reviewed": 7}).status_code == 400
    assert a.post("/security/access-reviews", json={"label": "Q4 2026", "users_reviewed": 0}).status_code == 400
    r = a.post("/security/access-reviews", json={"label": "Q4 2026", "users_reviewed": 7, "accesses_removed": 2,
                                                 "file_name": "Users_Access_2026-12-02.xlsx", "notes": "signed off"})
    assert r.status_code == 200
    rv = a.get("/security/access-reviews").json()["reviews"][0]
    assert (rv["label"], rv["users_reviewed"], rv["accesses_removed"], rv["by"]) == ("Q4 2026", 7, 2, "adm")
    assert as_("op1").post("/security/access-reviews", json={"label": "x", "users_reviewed": 1}).status_code == 403


# ── 5. phone sessions ────────────────────────────────────────────────────────
def test_phone_login_gets_short_idle_limited_session(env):
    _, db, app = env
    app.dependency_overrides.pop(get_current_user, None)      # real token checks
    c = TestClient(app)
    pc = c.post("/login", json={"username": "op1", "password": "Secret@1"}, headers=PC).json()["access_token"]
    ph = c.post("/login", json={"username": "op1", "password": "Secret@1"}, headers=PHONE).json()["access_token"]
    p_pc = jwt.decode(pc, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    p_ph = jwt.decode(ph, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    assert "mob" not in p_pc and p_ph["mob"] == 1 and p_ph["sid"]
    now = datetime.utcnow().timestamp()
    assert p_ph["exp"] - now <= settings.MOBILE_SESSION_MAX_MINUTES * 60 + 5
    assert p_pc["exp"] - now > settings.MOBILE_SESSION_MAX_MINUTES * 60 or settings.ACCESS_TOKEN_EXPIRE_MINUTES <= settings.MOBILE_SESSION_MAX_MINUTES
    h = {"Authorization": f"Bearer {ph}"}
    assert c.get("/me/account-status", headers=h).status_code == 200
    auth_core._phone_seen[p_ph["sid"]] -= 31 * 60                 # 31 minutes without use
    r = c.get("/me/account-status", headers=h)
    assert r.status_code == 401 and "without use" in r.json()["detail"]
    assert c.get("/me/account-status", headers={"Authorization": f"Bearer {pc}"}).status_code == 200
