# tests/test_inventory_portal.py - Blinkit Inventory Portal API (26 Nov 2026; warehouse level since 10 Dec 2026).
# In-memory SQLite, auth overridden per test (same approach as conftest.py).
import io
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.database import Base, get_db
from app.models import UsersMaster, LocationMaster, ItemMaster, BlinkitStoreMaster, WarehouseStoreMapping
from app.models.inventory import InventoryEntry
from app.models.security import AuditLog
from app.routers import inventory as inv
from app.services.inventory_access import set_access, get_access
from tests.conftest import engine, TestingSession


@pytest.fixture()
def env():
    Base.metadata.create_all(bind=engine)
    db = TestingSession()
    db.add_all([
        LocationMaster(warehouse_code="WH1", warehouse_name="Mumbai DC"),
        LocationMaster(warehouse_code="WH2", warehouse_name="Pune DC"),
        LocationMaster(warehouse_code="WH3", warehouse_name="Delhi DC"),
        LocationMaster(warehouse_code="WH4", warehouse_name="Nagpur DC"),
        ItemMaster(Item_number="SKU1", Product_name="Bisleri 1L x 12"),
        ItemMaster(Item_number="SKU2", Product_name="Bisleri 500ml x 24"),
        # the store tables are kept but no longer used
        BlinkitStoreMaster(store_code="C100", store_name="Blinkit Andheri"),
        UsersMaster(username="op1", first_name="Op", last_name="One", role="Bisleri Inventory Operator"),
        UsersMaster(username="op2", first_name="Op", last_name="Two", role="Bisleri Inventory Operator"),
        UsersMaster(username="op3", first_name="Op", last_name="Three", role="Bisleri Inventory Operator"),
        UsersMaster(username="op4", first_name="Op", last_name="Four", role="Bisleri Inventory Operator"),
        UsersMaster(username="bk1", first_name="Blink", last_name="One", role="Blinkit Inventory Viewer"),
        UsersMaster(username="adm", first_name="Admin", last_name="X", role="IT Admin"),
        UsersMaster(username="sg", first_name="Guard", last_name="X", role="Security Guard"),
    ])
    db.flush()
    db.add(WarehouseStoreMapping(warehouse_code="WH1", store_code="C100"))
    db.flush()
    # one warehouse per operator (op1 and op2 share WH1); op3 covers two warehouses; op4 has none yet
    set_access(db, "op1", "bisleriinventoryoperator", ["WH1"])
    set_access(db, "op2", "bisleriinventoryoperator", ["WH1"])
    set_access(db, "op3", "bisleriinventoryoperator", ["WH2", "WH3"])
    db.commit()
    # The test DB shares ONE connection; the first audit() call inspects the schema, which would roll back
    # a pending change. Warm that check up first (not an issue on PostgreSQL, which uses its own connection).
    from app.services.security import security_ready
    security_ready(db)

    app = FastAPI()
    app.include_router(inv.router)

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

    def as_(username):
        state["user"] = db.query(UsersMaster).get(username)
        return client
    yield as_, db
    db.close()
    Base.metadata.drop_all(bind=engine)


def line(**kw):
    d = {"warehouse_code": "WH1", "sku_code": "SKU1", "quantity": 5}
    d.update(kw)
    return d


def _submit(c, *lines):
    r = c.post("/inventory/batches", json={"lines": list(lines)})
    assert r.status_code == 200, r.text
    return r.json()


def _entries(c, d1=None, d2=None, **extra):
    d1 = d1 or inv._today().isoformat()
    r = c.get("/inventory/entries", params={"date_from": d1, "date_to": d2 or d1, "page_size": 200, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def _direct(db, **kw):
    """A saved line for another day (the screens only accept today)."""
    d = dict(submission_id=1, inv_date=inv._today() - timedelta(days=1), warehouse_code="WH1", warehouse_name="Mumbai DC",
             sku_code="SKU1", sku_name="Bisleri 1L x 12", quantity=3, created_by="op1")
    d.update(kw)
    e = InventoryEntry(**d)
    db.add(e); db.commit()
    return e


# ── access ────────────────────────────────────────────────────────────────────
def test_set_access_rules(env):
    as_, db = env
    from fastapi import HTTPException
    assert get_access(db, "op1")["warehouses"] == ["WH1"] and get_access(db, "op3")["warehouses"] == ["WH2", "WH3"]
    with pytest.raises(HTTPException):
        set_access(db, "op1", "bisleriinventoryoperator", [])                    # an operator needs a warehouse
    with pytest.raises(HTTPException):
        set_access(db, "op1", "bisleriinventoryoperator", ["NOPE"])              # unknown warehouse
    db.rollback()
    set_access(db, "op1", "bisleriinventoryoperator", ["wh2"])                   # replaced, case-insensitive
    db.flush()
    assert get_access(db, "op1")["warehouses"] == ["WH2"]
    set_access(db, "bk1", "blinkitinventoryviewer", ["WH1"], "C100")             # a viewer has no warehouse or store
    db.flush()
    assert get_access(db, "bk1")["warehouses"] == []
    set_access(db, "op1", "securityguard", ["WH1"])                              # moving off the portal role clears it
    db.flush()
    assert get_access(db, "op1")["warehouses"] == []
    db.rollback()


def test_lookups_scope(env):
    as_, _ = env
    r = as_("op1").get("/inventory/lookups").json()
    assert r["kind"] == "operator" and [w["code"] for w in r["warehouses"]] == ["WH1"]     # his own warehouse only
    assert "stores" not in r and "pairs" not in r
    assert [w["code"] for w in as_("op3").get("/inventory/lookups").json()["warehouses"]] == ["WH2", "WH3"]
    assert as_("op4").get("/inventory/lookups").json()["warehouses"] == []                  # nothing assigned yet
    v = as_("bk1").get("/inventory/lookups").json()
    # a viewer lists every warehouse; "assigned" = a Bisleri operator is assigned (the default list)
    assert [(w["code"], w["assigned"]) for w in v["warehouses"]] == [("WH1", True), ("WH2", True), ("WH3", True), ("WH4", False)]
    assert as_("adm").get("/inventory/lookups").json()["kind"] == "admin"
    assert as_("sg").get("/inventory/lookups").status_code == 403


# ── entering stock ────────────────────────────────────────────────────────────
def test_submit_rules(env):
    as_, db = env
    c = as_("op1")
    past = (inv._today() - timedelta(days=1)).isoformat()
    future = (inv._today() + timedelta(days=1)).isoformat()
    r = c.post("/inventory/batches", json={"lines": [
        line(),                                    # 0 ok
        line(inv_date=past),                       # 1 only today
        line(inv_date=future),                     # 2 only today
        line(warehouse_code="WH2"),                # 3 not his warehouse
        line(sku_code="XXX"),                      # 4 unknown sku
        line(quantity=2.5),                        # 5 fractional
        line(quantity=0),                          # 6 zero
        line(sku_code=None, sku_name="bisleri 500ml x 24", quantity=3, batch_no="B1"),   # 7 by name
        {"sku_code": "SKU2", "quantity": 4},       # 8 no warehouse and no date: his warehouse, today
        line(inv_date=inv._today().isoformat()),   # 9 explicit today
    ]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["saved"] == 4 and [e["index"] for e in body["errors"]] == [1, 2, 3, 4, 5, 6]
    assert "today" in body["errors"][0]["error"] and "not assigned" in body["errors"][2]["error"]
    saved = db.query(InventoryEntry).all()
    assert {e.warehouse_code for e in saved} == {"WH1"} and {e.inv_date for e in saved} == {inv._today()}
    assert {e.warehouse_name for e in saved} == {"Mumbai DC"}
    # a user with two warehouses must say which; one with none cannot enter
    c3 = as_("op3")
    r3 = c3.post("/inventory/batches", json={"lines": [{"sku_code": "SKU1", "quantity": 1}, line(warehouse_code="WH3", quantity=2)]})
    assert r3.json()["saved"] == 1 and "Warehouse code is missing" in r3.json()["errors"][0]["error"]
    r4 = as_("op4").post("/inventory/batches", json={"lines": [line()]})
    assert r4.status_code == 400 and "No warehouse is assigned" in str(r4.json())
    # viewers / admin may not submit; nothing valid -> 400
    assert as_("bk1").post("/inventory/batches", json={"lines": [line()]}).status_code == 403
    assert as_("adm").post("/inventory/batches", json={"lines": [line()]}).status_code == 403
    assert as_("op1").post("/inventory/batches", json={"lines": [line(quantity=-1)]}).status_code == 400


def test_same_sku_added_again_is_a_new_row_that_adds_up(env):
    as_, db = env
    c = as_("op1")
    _submit(c, line(quantity=300))
    _submit(c, line(quantity=200, batch_no="B2"))            # morning and evening: two INSERTs, nothing updated
    rows = db.query(InventoryEntry).order_by(InventoryEntry.id).all()
    assert [(e.quantity, e.is_active, e.updated_at) for e in rows] == [(300, True, None), (200, True, None)]
    # the second addition leaves a fixed sentence in the audit trail (and only the second)
    sent = [a.details["summary"] for a in db.query(AuditLog).filter(AuditLog.action == "inventory_quantity_added").all()]
    assert len(sent) == 1 and "added 200 cases/jars to 300 already saved today. Total now 500." in sent[0]
    # Bisleri sees both lines, the totals add up
    op = _entries(c)
    assert op["total"] == 2 and op["total_cases"] == 500
    d = c.get("/inventory/dashboard").json()
    assert d["lines_today"] == 2 and d["cases_today"] == 500 and "stores_today" not in d
    # Blinkit sees ONE row with the added-up figure and nothing about the lines behind it
    t = inv._today().isoformat()
    v = _entries(as_("bk1"))
    assert v["total"] == 1 and v["results"][0]["quantity"] == 500 and v["total_cases"] == 500
    for k in ("batch_no", "mfg_date", "warehouse_code", "created_by", "sku_code", "is_active", "updated_by"):
        assert k not in v["results"][0]
    c = as_("op1")                                      # (one shared client: switch back)
    # the same SKU added twice inside one submission is also audited for the second line
    _submit(c, line(sku_code="SKU2", quantity=1), line(sku_code="SKU2", quantity=2))
    assert db.query(AuditLog).filter(AuditLog.action == "inventory_quantity_added").count() == 2
    # the line history of the later line says it was added
    later = [x for x in op["results"] if x["quantity"] == 200][0]
    assert "Added 200 cases/jars to 300" in c.get(f"/inventory/entries/{later['id']}/history").json()["added_note"]
    first = [x for x in op["results"] if x["quantity"] == 300][0]
    assert c.get(f"/inventory/entries/{first['id']}/history").json()["added_note"] is None


def test_add_up_check_shows_saved_and_total(env):
    as_, _ = env
    c = as_("op1")
    _submit(c, line(quantity=300))
    r = c.post("/inventory/batches/duplicates", json={"lines": [
        line(quantity=200),                                  # 0: repeats the saved SKU
        line(sku_code="SKU2", quantity=1, batch_no="X"),     # 1: new, but repeated below
        line(sku_code="SKU2", quantity=2, batch_no="Y"),     # 2: another batch is still the same SKU
        {"sku_code": "SKU1", "quantity": 0},                 # 3: invalid -> left to Submit All
    ]})
    assert r.status_code == 200, r.text
    dup = {d["index"]: d for d in r.json()["duplicates"]}
    assert sorted(dup) == [0, 1, 2]
    assert dup[0]["saved_total"] == 300 and dup[0]["total_after"] == 500 and dup[0]["saved"][0]["created_by"] == "op1"
    assert dup[1]["also_in_list"] == [2] and dup[1]["saved_total"] == 0 and dup[1]["total_after"] == 3
    assert "store_code" not in dup[0]
    assert as_("bk1").post("/inventory/batches/duplicates", json={"lines": [line()]}).status_code == 403


# ── what each role sees ───────────────────────────────────────────────────────
def test_operator_sees_only_his_warehouse_and_viewer_sees_sums(env):
    as_, db = env
    _submit(as_("op1"), line(quantity=5, batch_no="B9"), line(sku_code="SKU2", quantity=2))
    _submit(as_("op3"), line(warehouse_code="WH2", quantity=7))
    t = inv._today().isoformat()
    op1 = _entries(as_("op1"))
    assert op1["total"] == 2 and {r["warehouse_code"] for r in op1["results"]} == {"WH1"}
    assert "batch_no" in op1["results"][0] and "created_by" in op1["results"][0] and "store_code" not in op1["results"][0]
    assert _entries(as_("op3"))["total"] == 1 and _entries(as_("op4"))["total"] == 0
    assert _entries(as_("op2"))["total"] == 2                      # same warehouse as op1
    assert _entries(as_("adm"))["total"] == 3
    v = _entries(as_("bk1"))                                       # every warehouse, one row per warehouse + SKU
    assert v["total"] == 3 and v["total_cases"] == 14
    assert v["results"][0]["warehouse_name"] in ("Mumbai DC", "Pune DC")
    # filtering: only that warehouse; a warehouse with no stock gets a message
    f = _entries(as_("bk1"), warehouses="WH2,WH4")
    assert f["total"] == 1 and [w["code"] for w in f["no_data_warehouses"]] == ["WH4"]
    assert f["no_data_warehouses"][0]["name"] == "Nagpur DC"
    assert _entries(as_("bk1"), warehouses="WH3")["no_data_warehouses"][0]["code"] == "WH3"
    assert _entries(as_("bk1"))["no_data_warehouses"] == []
    far = (inv._today() + timedelta(days=100)).isoformat()
    assert as_("bk1").get(f"/inventory/entries?date_from={t}&date_to={far}").status_code == 400
    assert as_("bk1").get("/inventory/dashboard").status_code == 403
    d = as_("op1").get("/inventory/dashboard").json()
    assert d["lines_today"] == 2 and d["cases_today"] == 7 and [w["code"] for w in d["warehouses"]] == ["WH1"]
    # export: operator columns have no store; viewer columns carry no batch / code / entered-by
    from openpyxl import load_workbook
    vx = load_workbook(io.BytesIO(as_("bk1").get(f"/inventory/export?date_from={t}&date_to={t}").content)).active
    assert [c.value for c in vx[1]] == ["Date", "BIPL Warehouse Name", "SKU Name", "Cases/Jars", "Updated Date & Time"]
    assert vx.max_row == 4
    ox = load_workbook(io.BytesIO(as_("op1").get(f"/inventory/export?date_from={t}&date_to={t}").content)).active
    assert [c.value for c in ox[1]][:5] == ["Date", "BIPL Warehouse Code", "BIPL Warehouse Name", "SKU Name", "Cases/Jars"]
    assert ox.max_row == 3


def test_history_lists_newest_date_first(env):
    as_, db = env
    _direct(db, inv_date=inv._today() - timedelta(days=2), quantity=1)
    _direct(db, inv_date=inv._today() - timedelta(days=1), quantity=2)
    _submit(as_("op1"), line(quantity=3))
    d1 = (inv._today() - timedelta(days=2)).isoformat()
    d2 = inv._today().isoformat()
    assert [r["inv_date"] for r in _entries(as_("op1"), d1, d2)["results"]] == [
        d2, (inv._today() - timedelta(days=1)).isoformat(), d1]
    assert [r["inv_date"] for r in _entries(as_("bk1"), d1, d2)["results"]] == [
        d2, (inv._today() - timedelta(days=1)).isoformat(), d1]


def test_admin_can_try_entry_and_preview_viewer_layout(env):
    as_, _ = env
    _submit(as_("op1"), line(batch_no="B9"), line(quantity=2))
    adm = as_("adm")
    assert adm.get("/inventory/dashboard").status_code == 200
    assert adm.get("/inventory/template").status_code == 200
    up = adm.post("/inventory/upload/check", files={"file": ("x.txt", b"x")})
    assert up.status_code == 400                         # reaches the file check (not 403)
    assert adm.post("/inventory/batches", json={"lines": [line()]}).status_code == 403   # still cannot save
    full = _entries(adm)
    assert "batch_no" in full["results"][0] and "created_by" in full["results"][0]
    pv = _entries(adm, as_viewer="true")
    assert pv["total"] == 1 and pv["results"][0]["quantity"] == 7 and "batch_no" not in pv["results"][0]
    assert adm.get(f"/inventory/export?date_from={inv._today()}&date_to={inv._today()}&as_viewer=true").status_code == 200
    op = _entries(as_("op1"), as_viewer="true")          # a normal operator cannot use the preview flag
    assert "batch_no" in op["results"][0]



def test_only_todays_lines_can_be_edited_or_withdrawn(env):
    """Older lines are locked for edit and withdraw (history stays readable)."""
    as_, db = env
    c = as_("op1")
    _submit(c, line(quantity=5))
    eid = _entries(c)["results"][0]["id"]
    row = db.query(InventoryEntry).filter(InventoryEntry.id == eid).first()
    row.inv_date = inv._today() - timedelta(days=1)          # the line is now yesterday's
    db.commit()
    r = c.patch(f"/inventory/entries/{eid}", json={"quantity": 9, "reason": "late fix"})
    assert r.status_code == 403 and "locked" in r.json()["detail"]
    r = c.post(f"/inventory/entries/{eid}/withdraw", json={"reason": "late"})
    assert r.status_code == 403
    assert c.get(f"/inventory/entries/{eid}/history").status_code == 200     # history still readable
    row.inv_date = inv._today()                                # today again: allowed
    db.commit()
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 9, "reason": "fix"}).status_code == 200

# ── edit / withdraw / history ─────────────────────────────────────────────────
def test_edit_withdraw_and_history(env):
    as_, db = env
    c = as_("op1")
    _submit(c, line(quantity=5, batch_no="B1"))
    e = _entries(c)["results"][0]
    eid = e["id"]
    assert e["edited"] is False
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 9}).status_code == 422          # reason required
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 9, "reason": "x"}).status_code == 400
    r = c.patch(f"/inventory/entries/{eid}", json={"quantity": 9, "batch_no": "", "reason": "typo in count"})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["changed"]) == ["product_batch_no", "quantity"]
    assert r.json()["entry"]["batch_no"] is None and r.json()["entry"]["quantity"] == 9 and "store_code" not in r.json()["entry"]
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 9, "reason": "same"}).status_code == 400      # nothing changed
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 0, "reason": "bad"}).status_code == 400
    assert c.patch(f"/inventory/entries/{eid}", json={"warehouse_code": "WH2", "reason": "wh"}).status_code == 400  # not his
    tomorrow = (inv._today() + timedelta(days=1)).isoformat()
    r = c.patch(f"/inventory/entries/{eid}", json={"inv_date": tomorrow, "reason": "later"})
    assert r.status_code == 400 and "cannot be changed" in r.json()["detail"]                    # the date is fixed
    # editing the SKU into one already saved today asks first (409), then goes through when accepted
    _submit(c, line(sku_code="SKU2", quantity=4))
    r = c.patch(f"/inventory/entries/{eid}", json={"sku_code": "SKU2", "reason": "wrong sku"})
    assert r.status_code == 409 and r.json()["detail"]["duplicates"][0]["quantity"] == 4
    r = c.patch(f"/inventory/entries/{eid}", json={"sku_code": "SKU2", "reason": "wrong sku", "allow_duplicate": True})
    assert r.status_code == 200 and r.json()["entry"]["sku_name"] == "Bisleri 500ml x 24"
    # any operator of the same warehouse may change the line; an operator of another warehouse may not
    assert as_("op2").patch(f"/inventory/entries/{eid}", json={"quantity": 11, "reason": "recount by op2"}).status_code == 200
    r = as_("op3").patch(f"/inventory/entries/{eid}", json={"quantity": 2, "reason": "nope"})
    assert r.status_code == 403 and "not assigned to you" in r.json()["detail"]
    assert as_("op3").post(f"/inventory/entries/{eid}/withdraw", json={"reason": "nope"}).status_code == 403
    assert as_("op3").get(f"/inventory/entries/{eid}/history").status_code == 404
    assert as_("op4").patch(f"/inventory/entries/{eid}", json={"quantity": 2, "reason": "nope"}).status_code == 403
    # viewers / admin cannot edit; viewers cannot read history; admin can
    assert as_("bk1").patch(f"/inventory/entries/{eid}", json={"quantity": 1, "reason": "abc"}).status_code == 403
    assert as_("bk1").get(f"/inventory/entries/{eid}/history").status_code == 403
    assert as_("adm").patch(f"/inventory/entries/{eid}", json={"quantity": 1, "reason": "abc"}).status_code == 403
    ev = as_("adm").get(f"/inventory/entries/{eid}/history").json()["events"]
    assert len(ev) == 3 and ev[0]["changed_by"] == "op2" and ev[-1]["reason"] == "typo in count"
    q = [x for x in ev[-1]["changes"] if x["field"] == "quantity"][0]
    assert (q["old"], q["new"]) == ("5", "9") and ev[-1]["changed_by"] == "op1"
    assert [x["label"] for x in ev[-1]["changes"]][0] in ("Cases/Jars", "Batch")
    # withdraw: reason required, leaves every view / total, keeps history, only once; op2 may withdraw op1's line
    assert as_("op2").post(f"/inventory/entries/{eid}/withdraw", json={"reason": ""}).status_code == 400
    assert as_("op2").post(f"/inventory/entries/{eid}/withdraw", json={"reason": "entered by mistake"}).status_code == 200
    c = as_("op1")
    assert _entries(c)["total"] == 1
    w = _entries(c, withdrawn="true")
    assert w["total"] == 1 and w["results"][0]["id"] == eid and w["results"][0]["is_active"] is False
    assert c.post(f"/inventory/entries/{eid}/withdraw", json={"reason": "again"}).status_code == 404
    last = c.get(f"/inventory/entries/{eid}/history").json()["events"][0]
    assert last["action"] == "withdraw" and last["reason"] == "entered by mistake" and last["changed_by"] == "op2"
    assert as_("bk1").get("/inventory/entries", params={"date_from": inv._today().isoformat(), "date_to": inv._today().isoformat(), "withdrawn": "true"}).status_code == 403


def test_sku_summary_is_one_date(env):
    as_, db = env
    c = as_("op1")
    today = inv._today().isoformat()
    yesterday = (inv._today() - timedelta(days=1)).isoformat()
    _submit(c, line(quantity=5), line(sku_code="SKU2", quantity=2), line(quantity=3))
    _direct(db, quantity=100)                                         # yesterday
    b = c.get("/inventory/sku-summary", params={"date_from": yesterday, "date_to": today}).json()
    assert b["on_date"] == today and b["dates"] == [today, yesterday] and b["total_cases"] == 10   # latest date; days never added
    assert [(x["sku_name"], x["cases"], x["lines"]) for x in b["rows"]] == [("Bisleri 1L x 12", 8, 2), ("Bisleri 500ml x 24", 2, 1)]
    assert all("sku_code" not in x for x in b["rows"])
    b = c.get("/inventory/sku-summary", params={"date_from": yesterday, "date_to": today, "on_date": yesterday}).json()
    assert b["on_date"] == yesterday and b["total_cases"] == 100
    v = as_("bk1").get("/inventory/sku-summary", params={"date_from": today, "date_to": today}).json()
    assert v["total_cases"] == 10 and all("sku_code" not in x for x in v["rows"])
    assert c.get("/inventory/sku-summary", params={"date_from": "2020-01-01", "date_to": "2020-01-02"}).json()["rows"] == []


def test_export_keeps_typed_formulas_as_text(env):
    """VAPT fix (1 Dec 2026): a batch typed as a formula comes out of the export as plain text."""
    as_, _ = env
    from openpyxl import load_workbook
    c = as_("op1")
    _submit(c, line(batch_no='=HYPERLINK("https://evil.example","x")'))
    d = inv._today().isoformat()
    r = c.get("/inventory/export", params={"date_from": d, "date_to": d})
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content))["Inventory"]
    cell = [x for x in ws[2] if isinstance(x.value, str) and x.value.startswith("=HYPERLINK")][0]
    assert cell.data_type == "s"


# ── Excel templates and upload ────────────────────────────────────────────────
def _upload(c, wb, name="f.xlsx"):
    buf = io.BytesIO(); wb.save(buf)
    r = c.post("/inventory/upload/check", files={"file": (name, buf.getvalue(), "application/octet-stream")})
    assert r.status_code == 200, r.text
    return r.json()


def test_both_templates_share_columns_and_prefill_date_and_warehouse(env):
    as_, _ = env
    from openpyxl import load_workbook
    heads = ["Date (DD/MM/YYYY)", "BIPL Warehouse Code", "SKU Name", "Cases/Jars", "Batch (optional)", "Manufacturing Date (optional)"]
    c = as_("op1")
    plain = load_workbook(io.BytesIO(c.get("/inventory/template").content))["Inventory"]
    guided_wb = load_workbook(io.BytesIO(c.get("/inventory/template/guided").content))
    guided = guided_wb["Inventory"]
    for ws in (plain, guided):
        assert [x.value for x in ws[1]] == heads            # same columns, same order, no store, no SKU code
        assert ws["A2"].value.date() == inv._today() and ws["B2"].value.startswith("WH1")    # today and his warehouse are pre-filled
        assert ws["A5001"].value.date() == inv._today()
    assert guided["B2"].value == "WH1 | Mumbai DC"
    assert sorted(r[1] for r in guided_wb["Lists"].iter_rows(min_row=2, values_only=True) if r[1]) == ["Bisleri 1L x 12", "Bisleri 500ml x 24"]
    assert len(guided.data_validations.dataValidation) == 5
    # two warehouses: nothing pre-filled for the warehouse, the list holds only his own, "CODE | NAME"
    g3 = load_workbook(io.BytesIO(as_("op3").get("/inventory/template/guided").content))
    assert g3["Inventory"]["B2"].value is None and g3["Inventory"]["A2"].value.date() == inv._today()
    assert [r[0] for r in g3["Lists"].iter_rows(min_row=2, values_only=True) if r[0]] == ["WH2 | Pune DC", "WH3 | Delhi DC"]
    p3 = load_workbook(io.BytesIO(as_("op3").get("/inventory/template").content))
    assert [r[0] for r in p3["Lists"].iter_rows(min_row=2, values_only=True) if r[0]] == ["WH2", "WH3"]
    # the admin may try it: every warehouse; others cannot
    ga = load_workbook(io.BytesIO(as_("adm").get("/inventory/template/guided").content))
    assert len([r for r in ga["Lists"].iter_rows(min_row=2, values_only=True) if r[0]]) == 4
    assert as_("bk1").get("/inventory/template/guided").status_code == 403
    assert as_("bk1").get("/inventory/template").status_code == 403
    assert as_("op4").get("/inventory/template").status_code == 400                # no warehouse assigned yet


def test_filled_template_is_checked_row_by_row(env):
    as_, _ = env
    from openpyxl import load_workbook
    c = as_("op1")
    wb = load_workbook(io.BytesIO(c.get("/inventory/template/guided").content))
    ws = wb["Inventory"]
    past = inv._today() - timedelta(days=1)
    ws["C2"], ws["D2"] = "Bisleri 500ml x 24", 7                      # date and warehouse already filled
    ws["C3"], ws["D3"] = "Bisleri 1L x 12", "x"                       # bad cases
    ws["C4"], ws["D4"] = "Bisleri 1L x 12", 2
    ws["A4"] = past                                                   # not today
    ws["B5"], ws["C5"], ws["D5"] = "WH2", "Bisleri 1L x 12", 2        # not his warehouse
    ws["C6"], ws["D6"], ws["E6"] = "Bisleri 1L x 12", 1, "B7"         # a batch is fine
    b = _upload(c, wb)                          # rows 7 .. 5001 hold only the pre-filled date and warehouse: empty rows
    assert b["total_rows"] == 5 and len(b["valid"]) == 2 and [e["row"] for e in b["errors"]] == [3, 4, 5]
    assert b["valid"][0]["sku_name"] == "Bisleri 500ml x 24" and b["valid"][0]["warehouse_code"] == "WH1"
    assert b["valid"][0]["warehouse_name"] == "Mumbai DC" and "store_code" not in b["valid"][0]
    assert "today" in b["errors"][1]["error"] and "not assigned" in b["errors"][2]["error"]
    bad = c.post("/inventory/upload/check", files={"file": ("x.csv", b"a,b", "text/csv")})
    assert bad.status_code == 400


def test_upload_accepts_code_name_labels_and_older_files(env):
    as_, _ = env
    from openpyxl import Workbook
    today = inv._today().strftime("%d/%m/%Y")

    def sheet(header, rows):
        wb = Workbook(); ws = wb.active; ws.title = "Inventory"; ws.append(header)
        for r in rows:
            ws.append(r)
        return wb
    c3 = as_("op3")
    b = _upload(c3, sheet(["Date", "BIPL Warehouse Code", "SKU Name", "Cases/Jars"],
                          [[today, "WH2 | Pune DC", "Bisleri 1L x 12", 2], [today, "WH3", "Bisleri 1L x 12", 1]]))
    assert [v["warehouse_code"] for v in b["valid"]] == ["WH2", "WH3"]
    # a user with two warehouses must give the warehouse column
    r = c3.post("/inventory/upload/check", files={"file": ("f.xlsx", _bytes(sheet(["Date", "SKU Name", "Cases/Jars"], [[today, "Bisleri 1L x 12", 1]])), "application/octet-stream")})
    assert r.status_code == 400 and "warehouse_code" in r.text
    # a user with ONE warehouse may leave out the date and the warehouse (they default); an older file's store column is ignored
    c1 = as_("op1")
    b = _upload(c1, sheet(["Blinkit Store Code", "SKU Name", "Cases/Jars"], [["C100", "Bisleri 1L x 12", 4]]))
    assert len(b["valid"]) == 1 and b["valid"][0]["warehouse_code"] == "WH1" and b["valid"][0]["inv_date"] == inv._today().isoformat()
    b = _upload(c1, sheet(["Date", "Warehouse Code", "Store Code", "SKU Name", "Quantity (cases)"],
                          [[today, "WH1", "C100", "Bisleri 1L x 12", 3]]))
    assert len(b["valid"]) == 1


def _bytes(wb):
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


# ── SKU names: no rate, no item number ────────────────────────────────────────
def _add_rate_items(db):
    db.add_all([
        ItemMaster(Item_number="BIS-10L-110", Product_name="Bisleri Water  10LTR  01 (MRP 110)"),
        ItemMaster(Item_number="BIS-10L-100", Product_name="Bisleri Water  10LTR  01 (MRP 100)"),
        ItemMaster(Item_number="BIS-10L-108", Product_name="Bisleri Water 10LTR 01 (MRP 108)"),
        ItemMaster(Item_number="BISW-1L-240", Product_name="Bisleri Water 1LTR 12 (MRP 240)"),
        ItemMaster(Item_number="BIS-1L-240", Product_name="Bisleri Water 1LTR 12 (MRP 240)"),
        ItemMaster(Item_number="BIS-1L-216", Product_name="Bisleri Water 1LTR 12 (MRP 216)"),
    ])
    db.commit()


def test_sku_picker_lists_each_name_once_without_rate_or_number(env):
    from app.utils.sku_names import clean_sku_name
    assert clean_sku_name("Bisleri Water  10LTR  01 (MRP 100)") == "Bisleri Water 10LTR 01"
    assert clean_sku_name("Bisleri Water 1LTR 12 (mrp 240) ") == "Bisleri Water 1LTR 12"
    assert clean_sku_name(None) == "" and clean_sku_name("Plain name") == "Plain name"
    as_, db = env
    _add_rate_items(db)
    got = as_("op1").get("/inventory/skus", params={"q": "water"}).json()
    assert [g["name"] for g in got] == ["Bisleri Water 10LTR 01", "Bisleri Water 1LTR 12"]    # 6 items -> 2 products
    assert {g["name"]: g["code"] for g in got} == {"Bisleri Water 10LTR 01": "BIS-10L-100",    # first item number A-Z
                                                   "Bisleri Water 1LTR 12": "BIS-1L-216"}
    assert as_("op1").get("/inventory/skus", params={"q": "MRP"}).json() == []                # the rate is not searchable
    assert len(as_("op1").get("/inventory/skus").json()) == 4
    assert as_("bk1").get("/inventory/skus").status_code == 200                                # any portal user


def test_line_saved_by_name_uses_the_first_item_and_shows_the_clean_name(env):
    as_, db = env
    _add_rate_items(db)
    c = as_("op1")
    r = c.post("/inventory/batches", json={"lines": [
        line(sku_code=None, sku_name="bisleri water 10ltr 01", quantity=4),             # picked by name, rate-free
        line(sku_code="BIS-10L-110", quantity=6),                                       # an old screen that sends an item number
    ]})
    assert r.status_code == 200 and r.json()["saved"] == 2, r.text
    rows = _entries(c)["results"]
    assert {x["sku_name"] for x in rows} == {"Bisleri Water 10LTR 01"}
    assert {x["sku_code"] for x in rows} == {"BIS-10L-100", "BIS-10L-110"}              # stored as items, never displayed
    t = inv._today().isoformat()
    b = c.get("/inventory/sku-summary", params={"date_from": t, "date_to": t}).json()
    assert [(x["sku_name"], x["cases"], x["lines"]) for x in b["rows"]] == [("Bisleri Water 10LTR 01", 10, 2)]
    # Blinkit sees one summed row for the product, whatever the item
    v = _entries(as_("bk1"))
    assert v["total"] == 1 and v["results"][0]["quantity"] == 10 and v["results"][0]["sku_name"] == "Bisleri Water 10LTR 01"
    c = as_("op1")                                      # (one shared client: switch back)
    # the add-up check treats the items of one product as the same SKU
    d = c.post("/inventory/batches/duplicates", json={"lines": [
        line(sku_code=None, sku_name="Bisleri Water 10LTR 01 (MRP 108)", quantity=1)]}).json()["duplicates"]
    assert len(d) == 1 and len(d[0]["saved"]) == 2 and d[0]["saved_total"] == 10
    eid = rows[0]["id"]
    other = "BIS-10L-110" if rows[0]["sku_code"] == "BIS-10L-100" else "BIS-10L-100"
    assert c.patch(f"/inventory/entries/{eid}", json={"sku_code": other, "reason": "same product"}).status_code == 400   # nothing changed


def test_exports_and_history_never_show_item_numbers_or_rates(env):
    as_, db = env
    from openpyxl import load_workbook
    _add_rate_items(db)
    c = as_("op1")
    _submit(c, line(sku_code="BIS-10L-110", quantity=4))
    t = inv._today().isoformat()
    for who in ("op1", "adm", "bk1"):
        wb = load_workbook(io.BytesIO(as_(who).get("/inventory/export", params={"date_from": t, "date_to": t}).content))
        cells = [str(v) for ws in wb.worksheets for row in ws.iter_rows(values_only=True) for v in row if v is not None]
        assert "Bisleri Water 10LTR 01" in cells and not any("MRP" in x or "BIS-10L" in x for x in cells), who
        assert "SKU Code" not in cells, who
    c = as_("op1")
    eid = _entries(c)["results"][0]["id"]
    assert c.patch(f"/inventory/entries/{eid}", json={"sku_code": "BISW-1L-240", "reason": "wrong sku"}).status_code == 200
    ev = c.get(f"/inventory/entries/{eid}/history").json()["events"][0]["changes"]
    sku = [x for x in ev if x["field"] == "sku_code"][0]
    assert (sku["old"], sku["new"]) == ("Bisleri Water 10LTR 01", "Bisleri Water 1LTR 12")


# ── the store tables are kept; the admin mapping endpoints still work but nothing reads them ──
def test_mapping_admin_endpoints_still_work_but_are_not_used(env):
    as_, db = env
    r = as_("adm").get("/inventory/mapping")
    assert r.status_code == 200
    assert {w["code"]: w["stores"] for w in r.json()["warehouses"]}["WH1"] == ["C100"]
    assert as_("op1").get("/inventory/mapping").status_code == 403
    assert as_("adm").put("/inventory/mapping/WH2", json={"stores": ["C100"]}).status_code == 200
    # entering stock does not depend on the mapping: WH4 has none and an operator of WH4 can still enter
    set_access(db, "op4", "bisleriinventoryoperator", ["WH4"]); db.commit()
    assert _submit(as_("op4"), line(warehouse_code="WH4"))["saved"] == 1
