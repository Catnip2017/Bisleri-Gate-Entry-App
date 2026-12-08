# tests/test_all_routes_smoke_pg.py - opens EVERY screen's GET endpoint as EVERY
# role on a real PostgreSQL database and fails on any server error (added 7 Dec 2026).
#
# Opt-in, same as tests/test_gate_entry_rm_reports.py: needs RUN_PG_TESTS=1 and
# DB_* pointing at a throwaway database whose name contains "test" (it is wiped
# and rebuilt from the schema snapshot).
#
# The RPA (Vendor Payment Advice, Monthly / Blinkit Sales Invoice) and Vehicle /
# Load dashboard endpoints read two other databases (RPA_Automation,
# Bisleri_dashboard). They are only swept when RUN_PG_DASHBOARD_TESTS=1 and the
# RPA_DB_* / HISTORICAL_DB_* settings point at databases that really have those
# tables (the schema files in "DB Schemas" for those two are incomplete).
import os
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from tests.test_gate_entry_rm_reports import RUN, _rebuild_database

pytestmark = pytest.mark.skipif(not RUN, reason="set RUN_PG_TESTS=1 and DB_* to a throwaway *test* database")
WITH_DASHBOARDS = os.getenv("RUN_PG_DASHBOARD_TESTS") == "1"
PW = "Smoke@Test123"
PC = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36"}
IST_TODAY = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()


@pytest.fixture(scope="module")
def world():
    _rebuild_database()
    from sqlalchemy import text
    from app.auth import get_password_hash
    from app.database import SessionLocal
    from app.main import app
    db = SessionLocal()
    db.execute(text("DELETE FROM user_gate_pass_locations; DELETE FROM users_master;"))
    db.execute(text("""INSERT INTO item_master(item_number, product_name) VALUES ('SKU1','Bisleri 1L x 12');
                       INSERT INTO blinkit_store_master(store_code, store_name, is_active) VALUES ('S1','Store One',true);
                       INSERT INTO warehouse_store_mapping(warehouse_code, store_code) VALUES ('WH1','S1');
                       INSERT INTO gate_pass_cancel_reasons(id, reason_text, sort_order) VALUES (1,'Wrong party',1);"""))
    db.execute(text("INSERT INTO users_master(username, first_name, last_name, role, password, is_active, phone_number) "
                    "VALUES ('adm','Admin','One','itadmin',:p,true,'9000000001')"), {"p": get_password_hash(PW)})
    db.commit()
    c = TestClient(app, headers=PC, raise_server_exceptions=False)

    def login(u):
        r = c.post("/login", json={"username": u, "password": PW})
        assert r.status_code == 200, f"login {u}: {r.text}"
        return {"Authorization": "Bearer " + r.json()["access_token"]}
    adm = login("adm")
    assert c.post("/copacker/register-location", json={"location_name": "LOC1"}, headers=adm).status_code in (201, 404)
    gp = [{"location_code": "HO", "is_default": True}]
    users = {
        "sg1": dict(role="securityguard", warehouse_code="WH1", site_code="MUM"),
        "gd1": dict(role="securityguard,gatepassdispatcher", warehouse_code="WH1", site_code="MUM", gate_pass_locations=gp),
        "sa1": dict(role="securityadmin", warehouse_code="WH1", site_code="MUM"),
        "gc1": dict(role="gatepasscreator", department="IT", gate_pass_locations=gp),
        "op1": dict(role="bisleriinventoryoperator", inventory_warehouses=["WH1"]),
        "bv1": dict(role="blinkitinventoryviewer", store_code="S1"),
    }
    for i, (u, extra) in enumerate(users.items()):
        r = c.post("/register", headers={**adm, "X-Audit-Reason": "test"},
                   json=dict(username=u, password=PW, first_name=u, last_name="T", phone_number=f"90000001{i:02d}", **extra))
        assert r.status_code == 200, f"register {u}: {r.text}"
    tokens = {"adm": adm, **{u: login(u) for u in users}}

    # Some data through the real API, so lists and reports have rows.
    assert c.post("/enhanced-manual-gate-entry", headers=tokens["sg1"],
                  json={"gate_type": "Gate-In", "vehicle_no": "MH01AB1234", "document_no": "INV1"}).status_code == 200
    assert c.post("/rm/create-entry", headers=tokens["sg1"],
                  json={"gate_type": "Gate-In", "vehicle_no": "MH01RM0001", "document_no": "D1", "name_of_party": "Acme",
                        "description_of_material": "Caps", "quantity": "10"}).status_code == 200
    r = c.post("/gate-pass", headers=tokens["gc1"], json={
        "pass_type": "NR", "location_code": "HO", "party_type": "Vendor", "party_code": "P001", "department": "IT",
        "mode_of_transport": "Hand Delivery",
        "lines": [{"item_type": "Item", "item_id": 1, "description": "Dell Laptop", "quantity": 1, "uom": "NOS"}]})
    assert r.status_code == 201, r.text
    pass_id = r.json()["id"]
    assert c.post("/inventory/batches", headers=tokens["op1"], json={"lines": [
        {"inv_date": IST_TODAY, "store_code": "S1", "warehouse_code": "WH1", "sku_code": "SKU1", "quantity": 5}]}).status_code == 200
    entry_id = db.execute(text("SELECT MIN(id) FROM inventory_entries")).scalar()
    db.close()
    subs = {"vehicle_no": "MH01AB1234", "username": "sg1", "gate_entry_no": "X", "pass_id": str(pass_id),
            "entry_id": str(entry_id), "alert_id": "1", "kind": "psd", "location_name": "LOC1",
            "session_id": "1", "path": "x.jpg", "full_path": "index.html"}
    return c, tokens, subs, app


def _get_routes(app):
    for r in app.routes:
        if not isinstance(r, APIRoute) or "GET" not in r.methods:
            continue
        if not WITH_DASHBOARDS and (r.path.startswith("/rpa/") or r.path.startswith("/dashboard-api/")):
            continue
        yield r


def test_no_get_endpoint_fails_for_any_role(world):
    c, tokens, subs, app = world
    q = {"date_from": IST_TODAY, "date_to": IST_TODAY, "q": "a", "location": "LOC1",
         "warehouse_name": "Mumbai DC", "vehicle_no": "MH01AB1234", "file": "x.pdf"}
    errors, checked = [], 0
    for r in _get_routes(app):
        url = r.path
        for k in re.findall(r"{([^}:]+)(?::path)?}", url):
            url = re.sub(r"{%s(?::path)?}" % k, subs.get(k, "1"), url)
        params = {p.name: q.get(p.name, "1") for p in r.dependant.query_params if p.required}
        for who, h in tokens.items():
            resp = c.get(url, headers=h, params=params)
            checked += 1
            if resp.status_code >= 500:
                errors.append(f"GET {r.path} as {who}: {resp.status_code} {resp.text[:150]}")
    assert checked > 500
    assert errors == [], "server errors:\n" + "\n".join(errors)


def test_third_parties_see_no_gate_data(world):
    """Blinkit viewers and inventory operators log in from outside the gate:
    the gate entry and raw material lists must come back empty for them."""
    c, tokens, _, _ = world
    for who in ("bv1", "op1"):
        assert c.get("/movements", headers=tokens[who]).json()["total_count"] == 0
        assert c.get("/rm/entries", headers=tokens[who]).json()["total_count"] == 0
        assert c.get("/records-needing-completion", headers=tokens[who]).json()["count"] == 0
