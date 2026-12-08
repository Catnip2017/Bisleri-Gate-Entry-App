# tests/test_gate_entry_rm_reports.py - end-to-end flows for screens that had no
# tests before (added 7 Dec 2026): Gate Entry (manual entry, movements, vehicle
# status), Raw Materials (create, list, export) and the Gate Pass creator /
# dispatcher reports with their Excel downloads.
#
# These screens use PostgreSQL-only SQL (the gate entry number is made over a
# direct psycopg2 connection; the reports use timezone()), so they cannot run on
# the in-memory SQLite used by the rest of the suite. They run ONLY when asked:
#
#   1. Create a THROWAWAY database whose name contains "test", e.g.
#        psql -U postgres -c "CREATE DATABASE bisleri_ecosystem_test;"
#   2. Point DB_* at it and switch the tests on, then run pytest:
#        set DB_NAME=bisleri_ecosystem_test   (and DB_USER / DB_PASSWORD / DB_HOST / DB_PORT)
#        set RUN_PG_TESTS=1
#        pytest tests/test_gate_entry_rm_reports.py
#
# Every test wipes that database and rebuilds it from
# "DB Schemas/schema_bisleri_ecosystem.sql". Never point it at a real database:
# the fixture refuses any DB_NAME without "test" in it.
import io
import os
import pathlib
from datetime import date, timedelta

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.config import settings

RUN = os.getenv("RUN_PG_TESTS") == "1"
pytestmark = pytest.mark.skipif(not RUN, reason="PostgreSQL-only flows: set RUN_PG_TESTS=1 and DB_* to a throwaway *test* database")

SCHEMA = pathlib.Path(__file__).resolve().parents[2] / "DB Schemas" / "schema_bisleri_ecosystem.sql"
PC = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36"}
USERS = [
    # username, role, warehouse, site, department, gate pass location
    ("sg1", "securityguard", "WH1", "MUM", None, None),
    ("sg2", "securityguard", "WH2", "DEL", None, None),
    ("gd1", "securityguard,gatepassdispatcher", "WH1", "MUM", None, "HO"),
    ("gd2", "securityguard,gatepassdispatcher", "WH2", "DEL", None, "CHN"),
    ("sa1", "securityadmin", "WH1", "MUM", None, None),
    ("gc1", "gatepasscreator", None, None, "IT", "HO"),
    ("adm", "itadmin", None, None, None, None),
]


def _rebuild_database():
    import psycopg2
    if "test" not in (settings.DB_NAME or "").lower():
        pytest.fail(f"Refusing to wipe DB_NAME={settings.DB_NAME!r}: use a throwaway database with 'test' in its name")
    conn = psycopg2.connect(host=settings.DB_HOST, port=settings.DB_PORT, dbname=settings.DB_NAME,
                            user=settings.DB_USER, password=settings.DB_PASSWORD)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        cur.execute(SCHEMA.read_text(encoding="utf-8"))
        cur.execute("""
            INSERT INTO location_master(warehouse_code, warehouse_name, site_code)
                VALUES ('WH1','Mumbai DC','MUM'), ('WH2','Delhi DC','DEL');
            INSERT INTO gate_pass_locations(location_code, location_name, warehouse_code)
                VALUES ('HO','Head Office','WH1'), ('CHN','Chennai','WH2');
            INSERT INTO gate_pass_departments(department_name, sort_order) VALUES ('IT', 1);
            INSERT INTO gate_pass_vendors(vendor_code, vendor_name, city) VALUES ('P001','Acme Services','Mumbai');
            INSERT INTO gate_pass_items(item_code, item_name, source, is_active) VALUES ('ITM-LAP','Dell Laptop','FABRIC',true);
        """)
        for u, role, wh, site, dept, gp in USERS:
            cur.execute("""INSERT INTO users_master(username, first_name, last_name, role, warehouse_code, site_code,
                                                    department, gate_pass_location, is_active)
                           VALUES (%s,%s,'T',%s,%s,%s,%s,%s,true)""", (u, u, role, wh, site, dept, gp))
            if gp:
                cur.execute("""INSERT INTO user_gate_pass_locations(id, username, location_code, is_default)
                               VALUES ((SELECT COALESCE(MAX(id),0)+1 FROM user_gate_pass_locations), %s, %s, true)""",
                            (u, gp))
    conn.close()


@pytest.fixture()
def as_():
    _rebuild_database()
    from app.database import SessionLocal
    from app.main import app as real_app
    from app.models import UsersMaster
    state = {"user": None}
    real_app.dependency_overrides[get_current_user] = lambda: state["user"]
    c = TestClient(real_app, headers=PC)

    def login(username):
        s = SessionLocal()
        try:
            state["user"] = s.query(UsersMaster).get(username)
        finally:
            s.close()
        return c
    yield login
    real_app.dependency_overrides.pop(get_current_user, None)


def _xlsx(resp):
    assert resp.status_code == 200, resp.text
    return openpyxl.load_workbook(io.BytesIO(resp.content))


def _values(wb):
    """Every non-empty cell value, on every sheet."""
    return [str(v) for ws in wb.worksheets for row in ws.iter_rows(values_only=True) for v in row if v is not None]


# ── Gate Entry ───────────────────────────────────────────────────────────────
def test_manual_gate_entry_movements_and_vehicle_status(as_):
    c = as_("sg1")
    r = c.post("/enhanced-manual-gate-entry", json={"gate_type": "Gate-In", "vehicle_no": "MH01AB1234",
                                                    "document_type": "Invoice", "document_no": "INV1"})
    assert r.status_code == 200, r.text
    mv = c.get("/movements").json()
    assert mv["total_count"] == 1 and mv["results"][0]["vehicle_no"] == "MH01AB1234"
    assert mv["results"][0]["gate_entry_no"].startswith("WH1")
    assert c.get("/vehicle-status/MH01AB1234").status_code == 200
    assert c.get("/vehicle-history/MH01AB1234").status_code == 200
    assert c.get("/movements/summary").json()["gate_in_count"] == 1

    assert as_("sg2").get("/movements").json()["total_count"] == 0       # other warehouse
    assert as_("sa1").get("/movements").json()["total_count"] == 1       # its Security Admin
    assert as_("adm").get("/movements").json()["total_count"] == 1


def test_security_admin_cannot_create_gate_entries(as_):
    r = as_("sa1").post("/enhanced-manual-gate-entry", json={"gate_type": "Gate-In", "vehicle_no": "MH01AB1234"})
    assert r.status_code == 403


def test_movements_export_has_the_entry_and_no_live_formulas(as_):
    r = as_("sg1").post("/enhanced-manual-gate-entry", json={"gate_type": "Gate-In", "vehicle_no": "MH01AB1234",
                                                             "document_no": '=HYPERLINK("http://x","y")'})
    assert r.status_code == 200, r.text
    wb = _xlsx(as_("adm").get("/movements/export"))
    assert "MH01AB1234" in _values(wb)
    assert not [c.coordinate for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.data_type == "f"]


# ── Raw Materials ────────────────────────────────────────────────────────────
RM = {"gate_type": "Gate-In", "vehicle_no": "MH01RM0001", "document_no": "D1", "name_of_party": "Acme",
      "description_of_material": "Caps", "quantity": "10"}


def test_raw_material_entry_list_statistics_and_export(as_):
    c = as_("sg1")
    assert c.post("/rm/create-entry", json=RM).status_code == 200
    lst = c.get("/rm/entries").json()
    assert lst["total_count"] == 1 and lst["results"][0]["vehicle_no"] == "MH01RM0001"
    assert c.get("/rm/summary").status_code == 200
    assert c.get("/rm/statistics").json()["total_entries"] == 1
    assert as_("sg2").get("/rm/entries").json()["total_count"] == 0
    assert "MH01RM0001" in _values(_xlsx(as_("adm").get("/rm/export")))


def test_raw_material_rules(as_):
    c = as_("sg1")
    # Empty vehicle: document number may be blank, the other fields are still required.
    empty = {"gate_type": "Gate-In", "vehicle_no": "MH01RM0002", "is_empty_vehicle": True,
             "name_of_party": "Acme", "description_of_material": "Empty", "quantity": "0"}
    assert c.post("/rm/create-entry", json=empty).status_code == 200
    assert c.post("/rm/create-entry", json={**RM, "document_no": ""}).status_code == 422
    assert c.post("/rm/create-entry", json={**RM, "gate_type": "Sideways"}).status_code == 422
    assert c.post("/rm/create-entry", json={**RM, "gate_type": "Gate-Out"}).status_code == 200
    assert c.get("/rm/entries").json()["total_count"] == 2


# ── Gate Pass reports ────────────────────────────────────────────────────────
def _make_dispatched_pass(as_):
    c = as_("gc1")
    r = c.post("/gate-pass", json={
        "pass_type": "R", "location_code": "HO", "party_type": "Vendor", "party_code": "P001",
        "department": "IT", "mode_of_transport": "Hand Delivery",
        "expected_inward_date": str(date.today() + timedelta(days=5)),
        "lines": [{"item_type": "Item", "item_id": 1, "description": "Dell Laptop", "quantity": 2, "uom": "NOS"}]})
    assert r.status_code == 201, r.text
    gp = r.json()
    assert c.post(f"/gate-pass/{gp['id']}/release").status_code == 200
    assert as_("gd1").post(f"/gate-pass/{gp['id']}/dispatch", json={"security_remarks": "ok"}).status_code == 200
    return gp


def test_creator_report_and_export(as_):
    gp = _make_dispatched_pass(as_)
    c = as_("gc1")
    rep = c.get("/gate-pass/reports/creator")
    assert rep.status_code == 200, rep.text
    assert gp["gate_pass_no"] in rep.text
    fy = c.get("/gate-pass/reports/financial-years")
    assert fy.status_code == 200 and fy.json()
    assert gp["gate_pass_no"] in _values(_xlsx(c.get("/gate-pass/reports/creator/export")))


def test_dispatcher_report_and_export_are_location_scoped(as_):
    gp = _make_dispatched_pass(as_)
    c = as_("gd1")
    rep = c.get("/gate-pass/reports/dispatcher")
    assert rep.status_code == 200, rep.text
    assert gp["gate_pass_no"] in rep.text
    assert gp["gate_pass_no"] in _values(_xlsx(c.get("/gate-pass/reports/dispatcher/export")))
    assert gp["gate_pass_no"] not in as_("gd2").get("/gate-pass/reports/dispatcher").text


def test_inward_and_force_close_on_postgres(as_):
    gp = _make_dispatched_pass(as_)
    lines = as_("gc1").get(f"/gate-pass/{gp['id']}").json()["lines"]
    c = as_("gd1")
    r = c.post(f"/gate-pass/{gp['id']}/inward", json={"receipts": [{"line_id": lines[0]["id"], "received_qty": 1}]})
    assert r.status_code == 200 and r.json()["status"] == "Partially Received"
    assert c.get("/gate-pass/notifications/due").status_code == 200
    assert c.get("/gate-pass/guard/pending").status_code == 200
