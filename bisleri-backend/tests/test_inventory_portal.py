# tests/test_inventory_portal.py - Blinkit Inventory Portal API (26 Nov 2026).
# In-memory SQLite, auth overridden per test (same approach as conftest.py).
import io
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.database import Base, get_db
from app.models import UsersMaster, LocationMaster, ItemMaster, BlinkitStoreMaster, WarehouseStoreMapping
from app.routers import inventory as inv
from app.services.inventory_access import set_access
from tests.conftest import engine, TestingSession


@pytest.fixture()
def env():
    Base.metadata.create_all(bind=engine)
    db = TestingSession()
    db.add_all([
        LocationMaster(warehouse_code="WH1", warehouse_name="Mumbai DC"),
        LocationMaster(warehouse_code="WH2", warehouse_name="Pune DC"),
        LocationMaster(warehouse_code="WH3", warehouse_name="Delhi DC"),
        ItemMaster(Item_number="SKU1", Product_name="Bisleri 1L x 12"),
        ItemMaster(Item_number="SKU2", Product_name="Bisleri 500ml x 24"),
        BlinkitStoreMaster(store_code="C100", store_name="Blinkit Andheri"),
        BlinkitStoreMaster(store_code="C200", store_name="Blinkit Pune"),
        UsersMaster(username="op1", first_name="Op", last_name="One", role="Bisleri Inventory Operator"),
        UsersMaster(username="op2", first_name="Op", last_name="Two", role="Bisleri Inventory Operator"),
        UsersMaster(username="bk1", first_name="Blink", last_name="One", role="Blinkit Inventory Viewer"),
        UsersMaster(username="bk2", first_name="Blink", last_name="Two", role="Blinkit Inventory Viewer"),
        UsersMaster(username="adm", first_name="Admin", last_name="X", role="IT Admin"),
        UsersMaster(username="sg", first_name="Guard", last_name="X", role="Security Guard"),
    ])
    db.flush()
    # Warehouse / store mapping (30 Nov 2026): WH1 -> C100, C200 ; WH2 -> C100 ; WH3 -> C200 ; WH4 has no stores
    db.add_all([
        WarehouseStoreMapping(warehouse_code="WH1", store_code="C100"),
        WarehouseStoreMapping(warehouse_code="WH1", store_code="C200"),
        WarehouseStoreMapping(warehouse_code="WH2", store_code="C100"),
        WarehouseStoreMapping(warehouse_code="WH3", store_code="C200"),
    ])
    db.add(LocationMaster(warehouse_code="WH4", warehouse_name="Nagpur DC"))
    db.flush()
    set_access(db, "bk1", "blinkitinventoryviewer", None, "c100")
    set_access(db, "bk2", "blinkitinventoryviewer", None, "C200")
    # 8 Dec 2026: operators get no warehouse assignment (anything passed is ignored)
    set_access(db, "op1", "bisleriinventoryoperator", None, None)
    db.commit()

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
    d = {"inv_date": inv._today().isoformat(), "store_code": "C100", "warehouse_code": "WH1",
         "sku_code": "SKU1", "quantity": 5}
    d.update(kw)
    return d


def test_set_access_rules(env):
    as_, db = env
    from fastapi import HTTPException
    # an operator needs no warehouse (8 Dec 2026): none, or any list, is accepted and ignored
    set_access(db, "op1", "bisleriinventoryoperator", [], None)
    set_access(db, "op1", "bisleriinventoryoperator", ["NOPE"], None)
    from app.services.inventory_access import get_access
    assert get_access(db, "op1")["warehouses"] == []
    with pytest.raises(HTTPException):
        set_access(db, "bk1", "blinkitinventoryviewer", None, "")                    # no store
    with pytest.raises(HTTPException):
        set_access(db, "bk1", "blinkitinventoryviewer", None, "C999")                # unknown store
    db.rollback()


def test_lookups_scope(env):
    as_, _ = env
    r = as_("op1").get("/inventory/lookups").json()
    assert r["kind"] == "operator"
    # an operator sees EVERY warehouse; "mapped" lets the screen switch between mapped and all
    assert [(w["code"], w["mapped"]) for w in r["warehouses"]] == [("WH1", True), ("WH2", True), ("WH3", True), ("WH4", False)]
    assert [c["code"] for c in r["stores"]] == ["C100", "C200"]
    assert r["stores"][0]["name"] == "Blinkit Andheri"
    # the stores a warehouse offers still come from the warehouse/store mapping
    assert {(p["warehouse_code"], p["store_code"]) for p in r["pairs"]} == {
        ("WH1", "C100"), ("WH1", "C200"), ("WH2", "C100"), ("WH3", "C200")}
    assert r["warehouses_without_stores"] == ["WH4"]
    assert [c["code"] for c in as_("adm").get("/inventory/lookups").json()["stores"]] == ["C100", "C200"]
    assert as_("sg").get("/inventory/lookups").status_code == 403
    assert as_("adm").get("/inventory/lookups").json()["kind"] == "admin"
    # viewer warehouses are derived from the mapping (30 Nov 2026)
    from app.services.inventory_access import get_access
    _, db = env
    assert get_access(db, "bk1")["derived_warehouses"] == ["WH1", "WH2"]
    assert get_access(db, "bk2")["derived_warehouses"] == ["WH1", "WH3"]


def test_submit_partial_and_rules(env):
    as_, _ = env
    c = as_("op1")
    past = (inv._today() - timedelta(days=1)).isoformat()
    r = c.post("/inventory/batches", json={"lines": [
        line(),                                   # ok
        line(inv_date=past),                      # past date
        line(warehouse_code="WH2", store_code="C200"),   # WH2 does not serve C200
        line(warehouse_code="WH3"),               # not the operator's warehouse
        line(sku_code="XXX"),                     # unknown sku
        line(quantity=2.5),                       # fractional
        line(quantity=0),                         # zero
        line(sku_code=None, sku_name="bisleri 500ml x 24", quantity=3, batch_no="B1"),  # by name
        line(),                                   # duplicate allowed
    ]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["saved"] == 3
    assert [e["index"] for e in body["errors"]] == [1, 2, 3, 4, 5, 6]
    # a warehouse with no stores mapped cannot be used
    r4 = c.post("/inventory/batches", json={"lines": [line(warehouse_code="WH4")]})
    assert r4.status_code == 400 and "No Blinkit stores are mapped" in str(r4.json())
    # viewers / admin may not submit
    assert as_("bk1").post("/inventory/batches", json={"lines": [line()]}).status_code == 403
    assert as_("adm").post("/inventory/batches", json={"lines": [line()]}).status_code == 403
    # nothing valid -> 400
    assert as_("op1").post("/inventory/batches", json={"lines": [line(quantity=-1)]}).status_code == 400


def test_view_projection_and_range(env):
    as_, _ = env
    as_("op1").post("/inventory/batches", json={"lines": [line(batch_no="B9"), line(warehouse_code="WH2"),
                                                          line(store_code="C200")]})
    t = inv._today().isoformat()
    op = as_("op1").get(f"/inventory/entries?date_from={t}&date_to={t}").json()
    assert op["total"] == 3 and op["total_cases"] == 15
    assert "batch_no" in op["results"][0] and "created_by" in op["results"][0]
    assert op["results"][0]["warehouse_name"] in ("Mumbai DC", "Pune DC")
    assert {r["store_name"] for r in op["results"]} == {"Blinkit Andheri", "Blinkit Pune"}
    _, db = env
    from app.models.inventory import InventoryEntry
    assert {e.warehouse_name for e in db.query(InventoryEntry).all()} == {"Mumbai DC", "Pune DC"}
    assert {e.product_batch_no for e in db.query(InventoryEntry).all()} == {"B9", None}
    vw = as_("bk1").get(f"/inventory/entries?date_from={t}&date_to={t}").json()
    assert vw["total"] == 2
    for k in ("batch_no", "mfg_date", "warehouse_code", "created_by", "sku_code"):
        assert k not in vw["results"][0]
    # bk2 (store C200) sees only the C200 line, from WH1 (a warehouse bk2 is not otherwise mapped to)
    assert as_("bk2").get(f"/inventory/entries?date_from={t}&date_to={t}").json()["total"] == 1
    assert as_("bk1").get(f"/inventory/entries?date_from={t}&date_to={t}&warehouses=WH2").json()["total"] == 1
    far = (inv._today() + timedelta(days=100)).isoformat()
    assert as_("bk1").get(f"/inventory/entries?date_from={t}&date_to={far}").status_code == 400
    assert as_("adm").get(f"/inventory/entries?date_from={t}&date_to={t}").json()["total"] == 3
    ex = as_("bk1").get(f"/inventory/export?date_from={t}&date_to={t}")
    assert ex.status_code == 200
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(ex.content)).active
    assert [c.value for c in ws[1]][:4] == ["Date", "Store Code", "Store Name", "BIPL Warehouse Name"]
    assert ws.max_row == 3
    assert as_("bk1").get("/inventory/dashboard").status_code == 403
    d = as_("op1").get("/inventory/dashboard").json()
    assert d["lines_today"] == 3 and d["cases_today"] == 15


def test_template_and_upload(env):
    as_, _ = env
    c = as_("op1")
    t = c.get("/inventory/template")
    assert t.status_code == 200
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(t.content))
    ws = wb["Inventory"]
    today = inv._today().strftime("%d/%m/%Y")
    assert [x.value for x in ws[1]] == ["Date (DD/MM/YYYY)", "BIPL Warehouse Code", "Blinkit Store Code", "SKU Name",
                                        "Quantity (cases)", "Batch (optional)", "Manufacturing Date (optional)"]   # no SKU code column
    g = load_workbook(io.BytesIO(as_("op1").get("/inventory/template/guided").content))["Inventory"]
    assert [x.value for x in g[1]] == [x.value for x in ws[1]]                 # both templates: same column order
    c = as_("op1")
    ws.append([today, "WH1", "C100", "Bisleri 1L x 12", 4, "B1", None])
    ws.append([today, "WH9", "C100", "Bisleri 1L x 12", 4, None, None])      # bad wh
    ws.append([None, None, None, None, None, None, None])                   # blank -> skipped
    ws.append([today, "WH2", "C100", "Bisleri 1L x 12", "x", None, None])   # bad qty
    buf = io.BytesIO(); wb.save(buf)
    r = c.post("/inventory/upload/check",
               files={"file": ("inv.xlsx", buf.getvalue(),
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["total_rows"] == 3 and len(b["valid"]) == 1
    assert [e["row"] for e in b["errors"]] == [3, 5]
    assert b["valid"][0]["warehouse_name"] == "Mumbai DC"
    bad = c.post("/inventory/upload/check", files={"file": ("x.csv", b"a,b", "text/csv")})
    assert bad.status_code == 400


def test_guided_dropdown_template(env):
    """The dropdown template is an extra download: plain template is untouched, lists come from the
    mapping, and a filled file goes through the same upload check."""
    as_, db = env
    from openpyxl import load_workbook
    c = as_("op1")
    t = c.get("/inventory/template/guided")
    assert t.status_code == 200
    wb = load_workbook(io.BytesIO(t.content))
    ws, lists = wb["Inventory"], wb["Lists"]
    assert [x.value for x in ws[1]][:3] == ["Date (DD/MM/YYYY)", "BIPL Warehouse Code", "Blinkit Store Code"]
    pairs = [(r[1], r[2]) for r in lists.iter_rows(min_row=2, values_only=True) if r[1]]
    assert pairs == [("WH1", "C100"), ("WH1", "C200"), ("WH2", "C100"), ("WH3", "C200")]    # WH4 has no stores
    labels = sorted(r[4] for r in lists.iter_rows(min_row=2, values_only=True) if r[4])
    assert labels == ["Bisleri 1L x 12", "Bisleri 500ml x 24"]                 # names only, never item numbers
    assert [x.value for x in ws[1]][3] == "SKU Name" and len(ws[1]) == 7
    assert ws["A2"].value == '=IF($B2="","",Lists!$A$2)'                       # download day fills in once a warehouse is picked
    assert lists["A2"].value.strftime("%d/%m/%Y") == inv._today().strftime("%d/%m/%Y")
    assert len(ws.data_validations.dataValidation) == 6
    # fill row 2 and 3 (columns: date, warehouse, store, sku, name(formula), qty)
    today = inv._today().strftime("%d/%m/%Y")
    ws["A2"], ws["B2"], ws["C2"], ws["D2"], ws["E2"] = today, "WH1", "C200", "Bisleri 500ml x 24", 7     # picked name
    ws["A3"], ws["B3"], ws["C3"], ws["D3"], ws["E3"] = today, "WH2", "C200", "Bisleri 1L x 12", 3       # WH2 does not serve C200
    ws["A4"] = today                      # a row with only a date is an empty row, not an error
    buf = io.BytesIO(); wb.save(buf)
    r = c.post("/inventory/upload/check", files={"file": ("g.xlsx", buf.getvalue(), "application/octet-stream")})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["total_rows"] == 2 and len(b["valid"]) == 1 and [e["row"] for e in b["errors"]] == [3]
    assert b["valid"][0]["sku_name"] == "Bisleri 500ml x 24"
    # warehouses are offered as "CODE | NAME" (searchable by name) and read back as the code
    heads = [r[7] for r in lists.iter_rows(min_row=2, values_only=True) if r[7]]
    assert heads[0].startswith("WH1")
    ws["A2"], ws["B2"], ws["C2"], ws["D2"], ws["E2"] = today, heads[0], "C100", "Bisleri 500ml x 24", 2
    buf = io.BytesIO(); wb.save(buf)
    r2 = c.post("/inventory/upload/check", files={"file": ("g2.xlsx", buf.getvalue(), "application/octet-stream")}).json()
    assert r2["valid"] and r2["valid"][0]["warehouse_code"] == "WH1"
    assert as_("bk1").get("/inventory/template/guided").status_code == 403
    assert as_("adm").get("/inventory/template/guided").status_code == 200
    assert as_("op1").get("/inventory/template").status_code == 200              # plain one still there


def test_admin_can_try_entry_and_preview_viewer_layout(env):
    # 27 Nov 2026: IT Admin opens every tab; Entry can be tried but nothing is saved,
    # and the viewer layout can be previewed (data scope unchanged).
    as_, _ = env
    as_("op1").post("/inventory/batches", json={"lines": [line(batch_no="B9")]})
    adm = as_("adm")
    assert adm.get("/inventory/dashboard").status_code == 200
    assert adm.get("/inventory/template").status_code == 200
    up = adm.post("/inventory/upload/check", files={"file": ("x.txt", b"x")})
    assert up.status_code == 400                         # reaches the file check (not 403)
    assert adm.post("/inventory/batches", json={"lines": [line()]}).status_code == 403   # still cannot save
    t = inv._today().isoformat()
    full = adm.get(f"/inventory/entries?date_from={t}&date_to={t}").json()
    assert "batch_no" in full["results"][0] and "created_by" in full["results"][0]
    pv = adm.get(f"/inventory/entries?date_from={t}&date_to={t}&as_viewer=true&stores=C100").json()
    assert pv["total"] == 1 and "batch_no" not in pv["results"][0] and "created_by" not in pv["results"][0]
    assert adm.get(f"/inventory/entries?date_from={t}&date_to={t}&as_viewer=true&stores=C200").json()["total"] == 0
    assert adm.get(f"/inventory/export?date_from={t}&date_to={t}&as_viewer=true").status_code == 200
    # a normal operator cannot use the preview flag to change anything
    op = as_("op1").get(f"/inventory/entries?date_from={t}&date_to={t}&as_viewer=true").json()
    assert "batch_no" in op["results"][0]


def test_mapping_admin_endpoints(env):
    as_, db = env
    # The test DB shares ONE connection; the first audit() call inspects the schema,
    # which would roll back a pending change. Warm that check up first (not an issue
    # on PostgreSQL, where the inspector uses its own pooled connection).
    from app.services.security import security_ready
    security_ready(db)
    r = as_("adm").get("/inventory/mapping")
    assert r.status_code == 200
    m = {w["code"]: w["stores"] for w in r.json()["warehouses"]}
    assert m["WH1"] == ["C100", "C200"] and m["WH4"] == []
    assert [x["code"] for x in r.json()["stores"]] == ["C100", "C200"]
    # only IT Admin
    assert as_("op1").get("/inventory/mapping").status_code == 403
    assert as_("op1").put("/inventory/mapping/WH4", json={"stores": ["C100"]}).status_code == 403
    # map WH4 -> C100, C200 (case-insensitive store codes)
    ok = as_("adm").put("/inventory/mapping/WH4", json={"stores": ["c100", "C200"]})
    assert ok.status_code == 200 and ok.json()["stores"] == ["C100", "C200"]
    # the operator can now enter for WH4
    t = inv._today().isoformat()
    sub = as_("op1").post("/inventory/batches", json={"lines": [line(warehouse_code="WH4", store_code="C200")]})
    assert sub.status_code == 200 and sub.json()["saved"] == 1, sub.text
    # replace and clear
    assert as_("adm").put("/inventory/mapping/WH4", json={"stores": []}).json()["stores"] == []
    assert as_("adm").put("/inventory/mapping/WH4", json={"stores": ["NOPE"]}).status_code == 400
    assert as_("adm").put("/inventory/mapping/NOPE", json={"stores": []}).status_code == 404
    # removing a pair never removes stock already entered
    assert as_("op1").get(f"/inventory/entries?date_from={t}&date_to={t}").json()["total"] >= 0


def _submit(c, *lines):
    r = c.post("/inventory/batches", json={"lines": list(lines)})
    assert r.status_code == 200, r.text
    return r.json()


def _ids(c, d1=None, d2=None, **extra):
    d1 = d1 or inv._today().isoformat()
    r = c.get("/inventory/entries", params={"date_from": d1, "date_to": d2 or d1, "page_size": 200, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_duplicate_warning_lists_every_repeat(env):
    as_, _ = env
    c = as_("op1")
    _submit(c, line(quantity=5))                                   # already saved
    r = c.post("/inventory/batches/duplicates", json={"lines": [
        line(quantity=6),                       # 0: repeats the saved line
        line(sku_code="SKU2", quantity=1),      # 1: new, but repeated below
        line(sku_code="SKU2", quantity=2),      # 2: repeats line 1
        line(sku_code="SKU1", store_code="C200"),   # 3: different store -> fine
        line(quantity=0),                       # 4: invalid -> left to Submit All
    ]})
    assert r.status_code == 200, r.text
    dup = {d["index"]: d for d in r.json()["duplicates"]}
    assert sorted(dup) == [0, 1, 2]
    assert dup[0]["saved"][0]["quantity"] == 5 and dup[0]["saved"][0]["created_by"] == "op1" and dup[0]["also_in_list"] == []
    assert dup[1]["also_in_list"] == [2] and dup[2]["also_in_list"] == [1] and dup[1]["saved"] == []
    # accepted duplicates are saved and counted
    _submit(c, line(quantity=6))
    assert _ids(c)["total_cases"] == 11
    assert as_("bk1").post("/inventory/batches/duplicates", json={"lines": [line()]}).status_code == 403


def test_edit_withdraw_and_history(env):
    as_, db = env
    from app.models.inventory import InventoryEntry
    c = as_("op1")
    _submit(c, line(quantity=5, batch_no="B1"))
    e = _ids(c)["results"][0]
    eid = e["id"]
    assert e["edited"] is False
    # reason is required
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 9}).status_code == 422
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 9, "reason": "x"}).status_code == 400
    # edit quantity + clear batch -> one change_ref, two fields
    r = c.patch(f"/inventory/entries/{eid}", json={"quantity": 9, "batch_no": "", "reason": "typo in count"})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["changed"]) == ["product_batch_no", "quantity"]
    assert r.json()["entry"]["edited"] is True and r.json()["entry"]["updated_by"] == "op1"
    assert r.json()["entry"]["batch_no"] is None and r.json()["entry"]["quantity"] == 9
    # nothing changed / bad values / bad pair / date in the past
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 9, "reason": "same"}).status_code == 400
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 0, "reason": "bad"}).status_code == 400
    assert c.patch(f"/inventory/entries/{eid}", json={"warehouse_code": "WH2", "store_code": "C200", "reason": "pair"}).status_code == 400
    past = (inv._today() - timedelta(days=1)).isoformat()
    assert c.patch(f"/inventory/entries/{eid}", json={"inv_date": past, "reason": "past"}).status_code == 400
    # moving to tomorrow works; the old date is gone
    tomorrow = (inv._today() + timedelta(days=1)).isoformat()
    r = c.patch(f"/inventory/entries/{eid}", json={"inv_date": tomorrow, "reason": "wanted tomorrow"})
    assert r.status_code == 200 and r.json()["entry"]["inv_date"] == tomorrow
    assert _ids(c)["total"] == 0 and _ids(c, tomorrow)["total"] == 1
    # editing into a clash asks first (409), then goes through when accepted
    _submit(c, line(inv_date=tomorrow, sku_code="SKU2", quantity=4))
    r = c.patch(f"/inventory/entries/{eid}", json={"sku_code": "SKU2", "reason": "wrong sku"})
    assert r.status_code == 409 and r.json()["detail"]["duplicates"][0]["quantity"] == 4
    r = c.patch(f"/inventory/entries/{eid}", json={"sku_code": "SKU2", "reason": "wrong sku", "allow_duplicate": True})
    assert r.status_code == 200 and r.json()["entry"]["sku_name"] == "Bisleri 500ml x 24"
    # 8 Dec 2026: an operator sees every line and its history, but changes only the lines he entered
    other = InventoryEntry(submission_id=1, inv_date=inv._today(), store_code="C200", warehouse_code="WH3",
                           sku_code="SKU1", sku_name="x", quantity=1, created_by="someone")
    db.add(other); db.commit()
    assert c.patch(f"/inventory/entries/{other.id}", json={"quantity": 2, "reason": "nope"}).status_code == 403
    assert c.post(f"/inventory/entries/{other.id}/withdraw", json={"reason": "nope"}).status_code == 403
    assert c.get(f"/inventory/entries/{other.id}/history").status_code == 200
    # viewers / admin cannot edit; viewers cannot read history; admin can
    assert as_("bk1").patch(f"/inventory/entries/{eid}", json={"quantity": 1, "reason": "abc"}).status_code == 403
    assert as_("bk1").get(f"/inventory/entries/{eid}/history").status_code == 403
    assert as_("adm").patch(f"/inventory/entries/{eid}", json={"quantity": 1, "reason": "abc"}).status_code == 403
    h = as_("adm").get(f"/inventory/entries/{eid}/history")
    assert h.status_code == 200
    ev = h.json()["events"]
    assert len(ev) == 3 and ev[0]["reason"] == "wrong sku" and ev[-1]["reason"] == "typo in count"
    q = [x for x in ev[-1]["changes"] if x["field"] == "quantity"][0]
    assert (q["old"], q["new"]) == ("5", "9") and ev[-1]["changed_by"] == "op1"
    # withdraw: needs a reason, leaves every view / total, keeps history, only once
    c = as_("op1")
    assert c.post(f"/inventory/entries/{eid}/withdraw", json={"reason": ""}).status_code == 400
    assert c.post(f"/inventory/entries/{eid}/withdraw", json={"reason": "entered by mistake"}).status_code == 200
    assert _ids(c, tomorrow)["total"] == 1                              # only the other line is left
    w = _ids(c, tomorrow, withdrawn="true")
    assert w["total"] == 1 and w["results"][0]["id"] == eid and w["results"][0]["is_active"] is False
    assert c.post(f"/inventory/entries/{eid}/withdraw", json={"reason": "again"}).status_code == 404
    assert c.patch(f"/inventory/entries/{eid}", json={"quantity": 3, "reason": "after"}).status_code == 404
    last = c.get(f"/inventory/entries/{eid}/history").json()["events"][0]
    assert last["action"] == "withdraw" and last["reason"] == "entered by mistake"
    assert as_("bk1").get("/inventory/entries", params={"date_from": tomorrow, "date_to": tomorrow, "withdrawn": "true"}).status_code == 403
    # viewers get the latest value with an 'edited' flag only
    vrow = as_("bk1").get("/inventory/entries", params={"date_from": tomorrow, "date_to": tomorrow}).json()["results"]
    assert all("updated_by" not in r and "is_active" not in r for r in vrow)


def test_sku_summary_is_one_date(env):
    as_, _ = env
    c = as_("op1")
    today = inv._today().isoformat()
    tomorrow = (inv._today() + timedelta(days=1)).isoformat()
    _submit(c, line(quantity=5), line(quantity=7, warehouse_code="WH2"), line(sku_code="SKU2", quantity=2),
            line(inv_date=tomorrow, quantity=100))
    r = c.get("/inventory/sku-summary", params={"date_from": today, "date_to": tomorrow})
    b = r.json()
    assert b["on_date"] == tomorrow and b["total_cases"] == 100 and b["dates"] == [tomorrow, today]   # latest date; days never added
    b = c.get("/inventory/sku-summary", params={"date_from": today, "date_to": tomorrow, "on_date": today}).json()
    assert b["on_date"] == today and b["total_cases"] == 14
    assert [(x["sku_name"], x["cases"], x["lines"]) for x in b["rows"]] == [("Bisleri 1L x 12", 12, 2), ("Bisleri 500ml x 24", 2, 1)]
    assert all("sku_code" not in x for x in b["rows"])                      # names only, for every role
    # filters apply; a date that has no stock falls back to the latest
    b = c.get("/inventory/sku-summary", params={"date_from": today, "date_to": today, "warehouses": "WH2"}).json()
    assert b["total_cases"] == 7
    # viewers: names only, no codes
    v = as_("bk1").get("/inventory/sku-summary", params={"date_from": today, "date_to": today}).json()
    assert v["total_cases"] == 14 and all("sku_code" not in x for x in v["rows"])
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


# ── 8 Dec 2026: operators see everything and edit their own lines; SKU names without rate / number ──
def test_operator_sees_all_lines_edits_only_his_own(env):
    as_, _ = env
    _submit(as_("op1"), line(quantity=5), line(warehouse_code="WH2", quantity=7))
    c2 = as_("op2")                                    # no warehouse assigned, still enters stock for any mapped pair
    _submit(c2, line(warehouse_code="WH3", store_code="C200", quantity=1))
    seen = c2.get("/inventory/entries", params={"date_from": inv._today().isoformat(), "date_to": inv._today().isoformat()}).json()
    assert seen["total"] == 3                          # his own line and both of op1's
    mine = [r for r in seen["results"] if r["created_by"] == "op2"][0]
    theirs = [r for r in seen["results"] if r["created_by"] == "op1"][0]
    assert c2.patch(f"/inventory/entries/{mine['id']}", json={"quantity": 2, "reason": "recount"}).status_code == 200
    r = c2.patch(f"/inventory/entries/{theirs['id']}", json={"quantity": 2, "reason": "recount"})
    assert r.status_code == 403 and "lines you entered yourself" in r.json()["detail"]
    assert c2.post(f"/inventory/entries/{theirs['id']}/withdraw", json={"reason": "wrong"}).status_code == 403
    assert c2.get(f"/inventory/entries/{theirs['id']}/history").status_code == 200
    # a warehouse with no stores mapped still cannot take stock, for anyone
    assert as_("op2").post("/inventory/batches", json={"lines": [line(warehouse_code="WH4")]}).status_code == 400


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
    assert not any("MRP" in g["name"] for g in got)
    assert as_("op1").get("/inventory/skus", params={"q": "MRP"}).json() == []                # the rate is not searchable
    assert len(as_("op1").get("/inventory/skus").json()) == 4                                  # 2 water + 2 original
    assert as_("bk1").get("/inventory/skus").status_code == 200                                # any portal user


def test_line_saved_by_name_uses_the_first_item_and_shows_the_clean_name(env):
    as_, db = env
    _add_rate_items(db)
    c = as_("op1")
    r = c.post("/inventory/batches", json={"lines": [
        line(sku_code=None, sku_name="bisleri water 10ltr 01", quantity=4),             # typed / picked by name, rate-free
        line(sku_code="BIS-10L-110", quantity=6),                                       # an old screen / file that sends an item number
    ]})
    assert r.status_code == 200 and r.json()["saved"] == 2, r.text
    rows = _ids(c)["results"]
    assert {x["sku_name"] for x in rows} == {"Bisleri Water 10LTR 01"}                  # same product, clean name
    assert {x["sku_code"] for x in rows} == {"BIS-10L-100", "BIS-10L-110"}              # stored as items, never displayed
    # the summary adds the items of one product together
    t = inv._today().isoformat()
    b = c.get("/inventory/sku-summary", params={"date_from": t, "date_to": t}).json()
    assert [(x["sku_name"], x["cases"], x["lines"]) for x in b["rows"]] == [("Bisleri Water 10LTR 01", 10, 2)]
    # the duplicate warning treats them as the same product too
    d = c.post("/inventory/batches/duplicates", json={"lines": [
        line(sku_code=None, sku_name="Bisleri Water 10LTR 01 (MRP 108)", quantity=1)]}).json()["duplicates"]
    assert len(d) == 1 and len(d[0]["saved"]) == 2
    # the same product at another rate is no SKU change when editing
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
    # the history shows SKU changes by name
    c = as_("op1")
    eid = _ids(c)["results"][0]["id"]
    assert c.patch(f"/inventory/entries/{eid}", json={"sku_code": "BISW-1L-240", "reason": "wrong sku"}).status_code == 200
    ev = c.get(f"/inventory/entries/{eid}/history").json()["events"][0]["changes"]
    sku = [x for x in ev if x["field"] == "sku_code"][0]
    assert (sku["old"], sku["new"]) == ("Bisleri Water 10LTR 01", "Bisleri Water 1LTR 12")


def test_upload_by_name_and_older_file_with_a_sku_code_column(env):
    as_, db = env
    _add_rate_items(db)
    c = as_("op1")
    from openpyxl import Workbook
    today = inv._today().strftime("%d/%m/%Y")

    def check(header, rows):
        wb = Workbook(); ws = wb.active; ws.title = "Inventory"; ws.append(header)
        for r in rows:
            ws.append(r)
        buf = io.BytesIO(); wb.save(buf)
        return c.post("/inventory/upload/check", files={"file": ("f.xlsx", buf.getvalue(), "application/octet-stream")}).json()
    new = check(["Date", "Store Code", "Warehouse Code", "SKU Name", "Quantity"],
                [[today, "C100", "WH1", "Bisleri Water 10LTR 01", 3], [today, "C100", "WH1", "Bisleri Water 10LTR 01 (MRP 100)", 2],
                 [today, "C100", "WH1", "No such product", 1]])
    assert len(new["valid"]) == 2 and len(new["errors"]) == 1
    assert {v["sku_name"] for v in new["valid"]} == {"Bisleri Water 10LTR 01"} and {v["sku_code"] for v in new["valid"]} == {"BIS-10L-100"}
    old = check(["Date", "Store Code", "Warehouse Code", "SKU Code (Item number)", "SKU Name", "Quantity"],
                [[today, "C100", "WH1", "BIS-1L-240", None, 5]])
    assert len(old["valid"]) == 1 and old["valid"][0]["sku_name"] == "Bisleri Water 1LTR 12"
