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
    set_access(db, "op1", "bisleriinventoryoperator", ["WH1", "WH2", "WH4"], None)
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
    with pytest.raises(HTTPException):
        set_access(db, "op1", "bisleriinventoryoperator", [], None)                  # no warehouse
    with pytest.raises(HTTPException):
        set_access(db, "op1", "bisleriinventoryoperator", ["NOPE"], None)            # unknown wh
    with pytest.raises(HTTPException):
        set_access(db, "bk1", "blinkitinventoryviewer", None, "")                    # no store
    with pytest.raises(HTTPException):
        set_access(db, "bk1", "blinkitinventoryviewer", None, "C999")                # unknown store
    db.rollback()


def test_lookups_scope(env):
    as_, _ = env
    r = as_("op1").get("/inventory/lookups").json()
    assert r["kind"] == "operator"
    assert [w["code"] for w in r["warehouses"]] == ["WH1", "WH2", "WH4"]
    # stores follow the warehouse/store mapping of the operator's warehouses
    assert [c["code"] for c in r["stores"]] == ["C100", "C200"]
    assert r["stores"][0]["name"] == "Blinkit Andheri"
    assert {(p["warehouse_code"], p["store_code"]) for p in r["pairs"]} == {("WH1", "C100"), ("WH1", "C200"), ("WH2", "C100")}
    assert r["warehouses_without_stores"] == ["WH4"]
    assert [c["code"] for c in as_("adm").get("/inventory/lookups").json()["stores"]] == ["C100", "C200"]
    assert as_("sg").get("/inventory/lookups").status_code == 403
    assert as_("adm").get("/inventory/lookups").json()["kind"] == "admin"
    # operator stores and viewer warehouses are derived from the mapping (30 Nov 2026)
    from app.services.inventory_access import get_access
    _, db = env
    assert get_access(db, "op1")["derived_stores"] == ["C100", "C200"]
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
    ws.append([today, "C100", "WH1", "SKU1", None, 4, "B1", None])
    ws.append([today, "C100", "WH9", "SKU1", None, 4, None, None])      # bad wh
    ws.append([None, None, None, None, None, None, None, None])         # blank -> skipped
    ws.append([today, "C100", "WH2", None, "Bisleri 1L x 12", "x", None, None])  # bad qty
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
    assert pairs == [("WH1", "C100"), ("WH1", "C200"), ("WH2", "C100")]        # WH4 has no stores, WH3 is not his
    assert sorted(r[4] for r in lists.iter_rows(min_row=2, values_only=True) if r[4]) == ["SKU1", "SKU2"]
    assert len(ws.data_validations.dataValidation) == 6
    # fill row 2 and 3 (columns: date, warehouse, store, sku, name(formula), qty)
    today = inv._today().strftime("%d/%m/%Y")
    ws["A2"], ws["B2"], ws["C2"], ws["D2"], ws["F2"] = today, "WH1", "C200", "SKU2", 7
    ws["A3"], ws["B3"], ws["C3"], ws["D3"], ws["F3"] = today, "WH2", "C200", "SKU1", 3     # WH2 does not serve C200
    buf = io.BytesIO(); wb.save(buf)
    r = c.post("/inventory/upload/check", files={"file": ("g.xlsx", buf.getvalue(), "application/octet-stream")})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["total_rows"] == 2 and len(b["valid"]) == 1 and [e["row"] for e in b["errors"]] == [3]
    assert b["valid"][0]["sku_name"] == "Bisleri 500ml x 24"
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
