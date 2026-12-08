# tests/test_route_access_matrix.py - who may open what, across the WHOLE app (added 7 Dec 2026).
#
# Mounts the real application (app.main) and checks, role by role, that the
# admin-only, gate-pass, inventory, RPA, dashboard and security areas refuse
# every role that should not see them (403). Third-party roles (Co Packer,
# Blinkit Inventory Viewer) get extra attention because they log in from
# outside Bisleri. Only refusals are asserted here, so the test needs no data
# and no PostgreSQL: the role check runs before any query.
import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.database import Base, get_db
from app.main import app as real_app
from tests.conftest import TestingSession, engine, make_user

ROLES = {
    "itadmin": make_user("adm", "IT Admin"),
    "guard": make_user("sg1", "Security Guard", warehouse="WH1"),
    "guard_dispatcher": make_user("gd1", "Security Guard, Gate Pass Dispatcher", gp_loc="HO", warehouse="WH1"),
    "security_admin": make_user("sa1", "Security Admin", warehouse="WH1"),
    "creator": make_user("gc1", "Gate Pass Creator", gp_loc="HO", department="IT"),
    "copacker": make_user("cp1", "Co Packer"),
    "inv_operator": make_user("op1", "Bisleri Inventory Operator"),
    "inv_viewer": make_user("bv1", "Blinkit Inventory Viewer"),
}
NOT_ADMIN = [r for r in ROLES if r != "itadmin"]
THIRD_PARTY = ["copacker", "inv_viewer"]

# IT Admin only (GET unless a method is given).
ADMIN_ONLY = [
    "/list-users", "/users-overview", "/search-users?q=a", "/warehouses", "/user/sg1",
    "/admin-dashboard-stats", "/admin-rm-statistics", "/rm/admin-entries",
    "/sync/status", "/sync/logs", ("POST", "/sync/manual"),
    "/security/settings", "/security/alerts", "/security/audit", "/security/audit/export",
    "/security/audit/reviews", "/security/access-reviews", ("POST", "/security/alerts/run-now"),
    ("POST", "/security/users-access/export"),
    "/library/psd",   # PSDs are IT Admin only; User Guides are open to every role
    "/rpa/vpa/summary", "/rpa/vpa/records", "/rpa/msi/summary", "/rpa/msi/records",
    "/rpa/bsi/summary", "/rpa/bsi/records",
    "/dashboard-api/overview/stats", "/dashboard-api/tat/document", "/dashboard-api/load/trips",
    "/dashboard-api/loader/stats",
    "/inventory/mapping", "/inventory/stores", "/copacker/edit-logs",
]

# Gate pass: creators only / dispatchers (guard + GPD) only.
CREATOR_ONLY = ["/gate-pass", "/gate-pass/vendors", "/gate-pass/customers", "/gate-pass/items",
                "/gate-pass/assets", "/gate-pass/reports/creator", "/gate-pass/reports/creator/export"]
DISPATCHER_ONLY = ["/gate-pass/guard/pending", "/gate-pass/reports/dispatcher",
                   "/gate-pass/reports/dispatcher/export"]

# Gate entry / raw material screens and downloads that outsiders must never reach.
GATE_AREA = [
    "/vehicle-status/MH01AB1234", "/vehicle-history/MH01AB1234", "/unassigned-documents/MH01AB1234",
    "/movements/export", "/rm/export",
    ("POST", "/enhanced-manual-gate-entry", {"gate_type": "Gate-In", "vehicle_no": "MH01AB1234"}),
    ("POST", "/rm/create-entry", {"gate_type": "Gate-In", "vehicle_no": "MH01AB1234", "document_no": "D1",
                                   "name_of_party": "Acme", "description_of_material": "Caps", "quantity": "10"}),
]


@pytest.fixture()
def client():
    Base.metadata.create_all(engine)
    state = {"user": None}

    def _db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()
    real_app.dependency_overrides[get_db] = _db
    real_app.dependency_overrides[get_current_user] = lambda: state["user"]
    c = TestClient(real_app, raise_server_exceptions=False)

    def as_(role):
        state["user"] = ROLES[role]
        return c
    yield as_
    real_app.dependency_overrides.pop(get_db, None)
    real_app.dependency_overrides.pop(get_current_user, None)
    Base.metadata.drop_all(engine)


def _call(c, item):
    if isinstance(item, str):
        return c.get(item)
    method, url, *body = item
    return c.request(method, url, json=body[0] if body else {})


def _label(item):
    return item if isinstance(item, str) else f"{item[0]} {item[1]}"


@pytest.mark.parametrize("role", NOT_ADMIN)
def test_admin_only_areas_refuse_other_roles(client, role):
    c = client(role)
    allowed = [(_label(i), r.status_code) for i in ADMIN_ONLY if (r := _call(c, i)).status_code != 403]
    assert allowed == [], f"{role} was not refused (expected 403): {allowed}"


@pytest.mark.parametrize("role", ["itadmin", "guard", "guard_dispatcher", "security_admin",
                                  "copacker", "inv_operator", "inv_viewer"])
def test_gate_pass_creator_areas_refuse_non_creators(client, role):
    c = client(role)
    allowed = [(u, r.status_code) for u in CREATOR_ONLY if (r := c.get(u)).status_code != 403]
    assert allowed == [], f"{role} was not refused (expected 403): {allowed}"


@pytest.mark.parametrize("role", ["itadmin", "guard", "security_admin", "creator",
                                  "copacker", "inv_operator", "inv_viewer"])
def test_gate_pass_dispatcher_areas_refuse_non_dispatchers(client, role):
    c = client(role)
    allowed = [(u, r.status_code) for u in DISPATCHER_ONLY if (r := c.get(u)).status_code != 403]
    assert allowed == [], f"{role} was not refused (expected 403): {allowed}"


@pytest.mark.parametrize("role", THIRD_PARTY + ["inv_operator", "creator"])
def test_gate_entry_area_refuses_non_gate_roles(client, role):
    c = client(role)
    allowed = [(_label(i), r.status_code) for i in GATE_AREA if (r := _call(c, i)).status_code != 403]
    assert allowed == [], f"{role} was not refused (expected 403): {allowed}"


@pytest.mark.parametrize("role", ["guard", "guard_dispatcher", "security_admin", "creator", "copacker"])
def test_inventory_portal_refuses_non_inventory_roles(client, role):
    c = client(role)
    urls = ["/inventory/lookups", "/inventory/skus", "/inventory/dashboard", "/inventory/template",
            "/inventory/entries?date_from=2026-12-01&date_to=2026-12-01",
            "/inventory/sku-summary?date_from=2026-12-01&date_to=2026-12-01"]
    allowed = [(u, r.status_code) for u in urls if (r := c.get(u)).status_code != 403]
    assert allowed == [], f"{role} was not refused (expected 403): {allowed}"


def test_blinkit_viewer_cannot_save_or_download_templates(client):
    c = client("inv_viewer")
    assert c.post("/inventory/batches", json={"lines": []}).status_code == 403
    assert c.get("/inventory/template").status_code == 403
    assert c.get("/inventory/template/guided").status_code == 403
    assert c.get("/inventory/dashboard").status_code == 403


@pytest.mark.parametrize("role", THIRD_PARTY)
def test_third_parties_cannot_manage_users_or_change_access(client, role):
    c = client(role)
    assert c.post("/register", json={"username": "x", "password": "x", "first_name": "x",
                                      "last_name": "x", "role": "itadmin"}).status_code == 403
    assert c.put("/modify-user/sg1", json={"role": "itadmin"}).status_code in (403, 422)
    assert c.post("/reset-password", json={"username": "sg1", "new_password": "x"}).status_code in (403, 422)
    assert c.delete("/user/sg1/delete").status_code == 403
    assert c.post("/security/view-as/sg1").status_code == 403


def test_no_login_means_401_everywhere():
    """Without the override every protected route must demand a token."""
    c = TestClient(real_app, raise_server_exceptions=False)
    for item in ADMIN_ONLY + CREATOR_ONLY + DISPATCHER_ONLY + GATE_AREA:
        r = _call(c, item)
        assert r.status_code == 401, f"{_label(item)} answered {r.status_code} without a token"
