# tests/test_vapt_fixes.py - fixes made before the VAPT (1 Dec 2026):
#   2  role checks on the gate look-ups and on raw-material create
#   4  login lockout after repeated wrong passwords (app layer)
#   7  Excel formula injection guard
#   9  Co-Packer: switched off = 404, strict image uploads
import asyncio
import io
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI, UploadFile, HTTPException
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app.auth import get_current_user, get_password_hash
from app.config import settings
from app.database import Base, get_db
from app.models import UsersMaster
from app.models.security import AuditLog
from app.routers import auth as auth_module
from app.routers import copacker as copacker_module
from app.routers import gate as gate_module
from app.routers import raw_materials as rm_module
from app.services import security as sec
from app.utils.excel_safe import neutralize_formulas
from tests.conftest import TestingSession, engine

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200


@pytest.fixture()
def env():
    sec._reset_ready_cache()
    sec._seen_cache.clear()
    Base.metadata.create_all(engine)
    db = TestingSession()
    sec.security_ready(db)          # warm the schema check (see test_inventory_portal note)
    db.add_all([
        UsersMaster(username="g1", first_name="G", last_name="One", role="Security Guard",
                    warehouse_code="WH1", password=get_password_hash("Secret@1"), phone_number="9000000002"),
        UsersMaster(username="sa", first_name="S", last_name="Adm", role="Security Admin"),
        UsersMaster(username="adm", first_name="A", last_name="Dm", role="IT Admin"),
        UsersMaster(username="bk1", first_name="Blink", last_name="It", role="Blinkit Inventory Viewer"),
        UsersMaster(username="op1", first_name="Op", last_name="One", role="Bisleri Inventory Operator"),
        UsersMaster(username="cp1", first_name="Co", last_name="Pack", role="Co Packer"),
    ])
    db.commit()
    app = FastAPI()
    for r in (auth_module.router, gate_module.router, rm_module.router, copacker_module.router):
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
    client = TestClient(app, raise_server_exceptions=False)

    def as_(u):
        state["user"] = db.query(UsersMaster).get(u)
        return client
    yield as_, db, client
    db.close()
    Base.metadata.drop_all(bind=engine)
    sec._reset_ready_cache()


GATE_LOOKUPS = ["/search-recent-documents/MH01AB1234", "/vehicle-status/MH01AB1234",
                "/unassigned-documents/MH01AB1234", "/documents/MH01AB1234", "/vehicle-history/M"]


# ── 2. role checks ───────────────────────────────────────────────────────────
def test_gate_lookups_need_a_gate_role(env):
    as_, _, _ = env
    for user in ("bk1", "op1", "cp1"):                     # third-party / other portal users
        for url in GATE_LOOKUPS:
            r = as_(user).get(url)
            assert r.status_code == 403, (user, url, r.status_code)
            assert "Security Guards" in r.json()["detail"]
    for user in ("g1", "sa", "adm"):                       # the Gate Entry roles still get through
        for url in GATE_LOOKUPS:
            assert as_(user).get(url).status_code != 403, (user, url)


def test_raw_material_create_is_guards_only(env):
    as_, _, _ = env
    body = {"gate_type": "Gate-In", "vehicle_no": "MH01AB1234", "document_no": "D1", "name_of_party": "P",
            "description_of_material": "Caps", "quantity": "10"}
    for user in ("bk1", "op1", "cp1", "adm", "sa"):
        r = as_(user).post("/rm/create-entry", json=body)
        assert r.status_code == 403 and "Only Security Guards" in r.json()["detail"], (user, r.text)
    assert as_("g1").post("/rm/create-entry", json=body).status_code != 403


# ── 4. login lockout ─────────────────────────────────────────────────────────
def _login(c, u, p):
    return c.post("/login", json={"username": u, "password": p})


def test_login_locks_after_repeated_failures_and_unlocks(env, monkeypatch):
    _, db, c = env
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_ATTEMPTS", 5)
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_MINUTES", 15)
    for _ in range(5):
        assert _login(c, "g1", "wrong").status_code == 401
    r = _login(c, "g1", "Secret@1")                       # right password, but locked
    assert r.status_code == 429 and "Too many failed sign-in attempts" in r.json()["detail"]
    assert int(r.headers["Retry-After"]) > 0
    assert db.query(AuditLog).filter(AuditLog.action == "login_blocked").count() == 1
    # 20 minutes later the failures are outside the window -> unlocked
    for a in db.query(AuditLog).filter(AuditLog.action == "login_failed").all():
        a.created_at = datetime.utcnow() - timedelta(minutes=20)
    db.commit()
    assert _login(c, "g1", "Secret@1").status_code == 200


def test_lockout_counts_only_after_last_success_and_treats_unknown_names_alike(env, monkeypatch):
    _, db, c = env
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_ATTEMPTS", 3)
    for _ in range(2):
        _login(c, "g1", "wrong")
    assert _login(c, "g1", "Secret@1").status_code == 200   # success resets the count
    for _ in range(2):
        assert _login(c, "g1", "wrong").status_code == 401
    assert _login(c, "g1", "Secret@1").status_code == 200   # only 2 failures since the success
    # an unknown username gets the same lock message (no hint that it does not exist)
    for _ in range(3):
        assert _login(c, "nobody", "x").status_code == 401
    r = _login(c, "nobody", "x")
    assert r.status_code == 429
    # switched off
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_ATTEMPTS", 0)
    assert _login(c, "nobody", "x").status_code == 401


# ── 7. Excel formula injection ───────────────────────────────────────────────
def test_neutralize_formulas_keeps_text_as_typed():
    from openpyxl import Workbook, load_workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["=1+1", '=HYPERLINK("https://evil.example","x")', "+2", "-3+1", "@SUM(1)", "normal", -7, 12.5])
    other = wb.create_sheet("Inventory")
    other.append(['=IF(B2="","",1)'])                       # a sheet that keeps its formula on purpose
    assert neutralize_formulas(wb, skip_sheets=("Inventory",)) == 5
    buf = io.BytesIO(); wb.save(buf)
    back = load_workbook(io.BytesIO(buf.getvalue()))
    cells = list(back.active[1])
    assert [c.value for c in cells] == ["=1+1", '=HYPERLINK("https://evil.example","x")', "+2", "-3+1", "@SUM(1)", "normal", -7, 12.5]
    assert all(c.data_type == "s" for c in cells[:5]) and cells[6].data_type == "n"
    assert back["Inventory"]["A1"].data_type == "f"


# ── 9. Co-Packer ─────────────────────────────────────────────────────────────
def test_copacker_switched_off_answers_404_except_feature_status(env, monkeypatch):
    as_, _, _ = env
    monkeypatch.setattr(settings, "COPACKER_FEATURE_ENABLED", False)
    c = as_("cp1")
    assert c.get("/copacker/feature-status").json()["enabled"] is False
    for url in ("/copacker/locations", "/copacker/sku-search?q=a", "/copacker/image/x.jpg"):
        assert c.get(url).status_code == 404, url
    r = c.post("/copacker/submit-entry", data={"copacker_location": "L", "line_no": "1", "asset_model_id": "A",
                                               "entry_date": "2026-01-01", "entry_time": "10:00"},
               files={"image": ("a.jpg", JPEG, "image/jpeg")})
    assert r.status_code == 404


def _upload(name, data, ctype):
    return UploadFile(file=io.BytesIO(data), filename=name, headers=Headers({"content-type": ctype}))


def test_copacker_image_checks(monkeypatch):
    monkeypatch.setattr(settings, "COPACKER_MAX_IMAGE_MB", 1)
    read = copacker_module._read_image

    def check(name, data, ctype):
        try:
            return asyncio.run(read(_upload(name, data, ctype)))
        except HTTPException as e:
            return e.status_code
    assert check("photo.jpg", JPEG, "image/jpeg")[1] == "image/jpeg"
    assert check("photo.png", PNG, "image/png")[1] == "image/png"
    assert check("blob", JPEG, "application/octet-stream")[1] == "image/jpeg"   # phones without a type
    assert check("shell.html", JPEG, "image/jpeg") == 400        # wrong extension
    assert check("photo.jpg", JPEG, "text/html") == 400          # wrong declared type
    assert check("photo.jpg", b"<html>hi</html>", "image/jpeg") == 400   # renamed non-image
    assert check("photo.jpg", JPEG + b"\x00" * (1024 * 1024), "image/jpeg") == 413   # too big


def test_copacker_role_error_names_no_roles(env, monkeypatch):
    as_, _, _ = env
    monkeypatch.setattr(settings, "COPACKER_FEATURE_ENABLED", True)
    r = as_("bk1").get("/copacker/image/x.jpg")
    assert r.status_code == 403 and r.json()["detail"] == "Access denied."
