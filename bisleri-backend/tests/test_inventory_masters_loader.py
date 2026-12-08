# tests/test_inventory_masters_loader.py - warehouse master columns and the master loader
# (added 8 Dec 2026): location_master.site_type / warehouse_type, Alembic head vs the schema
# snapshot, reading the Bisleri warehouse / store / mapping Excels, and (opt-in, PostgreSQL)
# a real load that never wipes existing warehouse names.
#
# The PostgreSQL tests run only with RUN_PG_TESTS=1 and DB_* pointing at a throwaway database
# whose name contains "test" (same rule as tests/test_gate_entry_rm_reports.py).
import importlib.util
import pathlib
import re
import subprocess
import sys

import openpyxl
import pytest

from app.models import LocationMaster
from tests.test_gate_entry_rm_reports import RUN, _rebuild_database

BACKEND = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = BACKEND / "scripts" / "load_inventory_masters.py"
SCHEMA = BACKEND.parent / "DB Schemas" / "schema_bisleri_ecosystem.sql"


def _loader():
    spec = importlib.util.spec_from_file_location("load_inventory_masters", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _xlsx(path, header, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(r)
    wb.save(path)
    return str(path)


# ── no database needed ───────────────────────────────────────────────────────
def test_location_master_has_the_two_new_columns():
    cols = {c.name for c in LocationMaster.__table__.columns}
    assert {"warehouse_code", "warehouse_name", "site_code", "warehouse_id", "site_type", "warehouse_type"} <= cols


def test_alembic_has_one_head_and_the_schema_file_matches_it():
    revs, downs = {}, set()
    for f in (BACKEND / "migrations" / "versions").glob("*.py"):
        text = f.read_text(encoding="utf-8")
        rev = re.search(r"^revision(?:: str)?\s*=\s*'([^']+)'", text, re.M)
        down = re.search(r"^down_revision[^=]*=\s*'([^']+)'", text, re.M)
        revs[rev.group(1)] = f.name
        if down:
            downs.add(down.group(1))
    heads = set(revs) - downs
    assert len(heads) == 1, f"more than one Alembic head: {heads}"
    schema = SCHEMA.read_text(encoding="utf-8")
    stamp = re.search(r"INSERT INTO public\.alembic_version \(version_num\) VALUES \('([^']+)'\)", schema).group(1)
    assert stamp == heads.pop(), "DB Schemas/schema_bisleri_ecosystem.sql is stamped with a different revision than the migration head"
    block = re.search(r"CREATE TABLE public\.location_master \((.*?)\);", schema, re.S).group(1)
    assert "site_type" in block and "warehouse_type" in block


@pytest.mark.parametrize("header", [
    ["warehouse_code", "warehouse_name", "site_code", "warehouse_id", "site_type", "warehouse_type"],   # database names
    ["Warehouse", "Name", "Site", "Site Type", "Warehouse type"],                                      # client's Excel
])
def test_warehouse_excel_is_read_with_either_header_style(tmp_path, header):
    lm = _loader()
    row = {"warehouse_code": "SBD-AQUA", "warehouse_name": "BIPL - CP WAREHOUSE-AQUAPURE BEVERAGES LLP",
           "site_code": "SBD", "site_type": "Plant", "warehouse_type": None, "warehouse_id": None}
    names = {"Warehouse": "warehouse_code", "Name": "warehouse_name", "Site": "site_code",
             "Site Type": "site_type", "Warehouse type": "warehouse_type"}
    values = [row[names.get(h, h)] for h in header]
    recs, problems, cols = lm.read_sheet(_xlsx(tmp_path / "wh.xlsx", header, [values]), lm.WAREHOUSE_COLUMNS, "warehouse_code")
    assert problems == []
    assert recs[0]["warehouse_code"] == "SBD-AQUA" and recs[0]["site_type"] == "Plant" and recs[0]["site_code"] == "SBD"
    assert "warehouse_id" not in cols                       # never loaded, so never overwritten


def test_warehouse_excel_keeps_blank_name_rows_and_flags_repeats(tmp_path):
    lm = _loader()
    path = _xlsx(tmp_path / "wh.xlsx", ["warehouse_code", "warehouse_name", "site_code", "site_type", "warehouse_type"],
                 [["ABNT-EMT", None, "MUM", None, None], ["DEL-RINO", "RINOVA", "DEL", "Plant", None],
                  ["DEL-RINO", "RINOVA", "DEL", "Plant", None], [None, "no code", "X", None, None]])
    recs, problems, _ = lm.read_sheet(path, lm.WAREHOUSE_COLUMNS, "warehouse_code")
    assert [r["warehouse_code"] for r in recs] == ["ABNT-EMT", "DEL-RINO"]
    assert recs[0]["warehouse_name"] is None
    assert any("repeats" in p for p in problems) and any("empty" in p for p in problems)


def test_mapping_excel_accepts_database_headers(tmp_path):
    lm = _loader()
    path = _xlsx(tmp_path / "map.xlsx", ["warehouse_code", "store_code"],
                 [["LDH-PUNJ", "ldhc000376"], ["LDH-PUNJ", "LDHC000376"], ["ROM-YVT2", "NAGC000251"]])
    pairs, problems = lm.read_mapping(path)
    assert pairs == [("LDH-PUNJ", "LDHC000376"), ("ROM-YVT2", "NAGC000251")]
    assert len(problems) == 1


def test_store_excel_accepts_database_headers_and_keeps_names(tmp_path):
    lm = _loader()
    path = _xlsx(tmp_path / "st.xlsx", ["store_code", "store_name"],
                 [["rdpc000295", "Blink Commerce Private Limited"], ["HRNC000346", "BLINK COMMERCE PRIVATE LIMITED"]])
    recs, problems, _ = lm.read_sheet(path, lm.STORE_COLUMNS, "store_code")
    assert problems == []
    assert recs[0] == {"store_code": "RDPC000295", "store_name": "Blink Commerce Private Limited"}   # name kept as sent
    assert recs[1]["store_name"] == "BLINK COMMERCE PRIVATE LIMITED"


# ── PostgreSQL only ──────────────────────────────────────────────────────────
pg = pytest.mark.skipif(not RUN, reason="set RUN_PG_TESTS=1 and DB_* to a throwaway *test* database")


def _conn():
    import psycopg2
    from app.config import settings
    c = psycopg2.connect(host=settings.DB_HOST, port=settings.DB_PORT, dbname=settings.DB_NAME,
                         user=settings.DB_USER, password=settings.DB_PASSWORD)
    c.autocommit = True
    return c


@pg
def test_loader_never_wipes_existing_names_and_fills_the_new_columns():
    _rebuild_database()             # WH1 'Mumbai DC' / MUM and WH2 'Delhi DC' / DEL already exist
    lm = _loader()
    recs = [
        {"warehouse_code": "WH1", "warehouse_name": "RENAMED IN EXCEL", "site_code": "XXX", "site_type": "Depo", "warehouse_type": "Own"},
        {"warehouse_code": "WH2", "warehouse_name": None, "site_code": None, "site_type": "Plant", "warehouse_type": None},
        {"warehouse_code": "ABNT-EMT", "warehouse_name": None, "site_code": "MUM", "site_type": None, "warehouse_type": None},
        {"warehouse_code": "SBD-AQUA", "warehouse_name": "AQUAPURE", "site_code": "SBD", "site_type": "Plant", "warehouse_type": None},
    ]
    conn = _conn()
    with conn.cursor() as cur:
        new, upd, diffs, filled = lm.upsert_warehouses(cur, recs, overwrite_names=False)
        assert (new, upd) == (2, 2) and filled == 0
        assert ("WH1", "name", "Mumbai DC", "RENAMED IN EXCEL") in diffs and ("WH1", "site_code", "MUM", "XXX") in diffs
        cur.execute("SELECT warehouse_code, warehouse_name, site_code, site_type, warehouse_type FROM location_master ORDER BY 1")
        got = {r[0]: r[1:] for r in cur.fetchall()}
        assert got["WH1"] == ("Mumbai DC", "MUM", "Depo", "Own")          # name / site kept, new columns filled
        assert got["WH2"] == ("Delhi DC", "DEL", "Plant", None)           # blanks wipe nothing
        assert got["ABNT-EMT"] == (None, "MUM", None, None)               # blank-name warehouse loads as it is
        assert got["SBD-AQUA"] == ("AQUAPURE", "SBD", "Plant", None)
        # a second run changes nothing
        assert lm.upsert_warehouses(cur, recs, overwrite_names=False)[:2] == (0, 4)
        # a blank name in the database is filled from the Excel, and counted as filled (not as a difference)
        cur.execute("UPDATE location_master SET warehouse_name = '' WHERE warehouse_code = 'WH2'")
        _, _, d2, f2 = lm.upsert_warehouses(cur, [{"warehouse_code": "WH2", "warehouse_name": "Delhi DC (Excel)", "site_code": "DEL",
                                                   "site_type": None, "warehouse_type": None}], overwrite_names=False)
        assert f2 == 1 and d2 == []
        cur.execute("SELECT warehouse_name FROM location_master WHERE warehouse_code = 'WH2'")
        assert cur.fetchone()[0] == "Delhi DC (Excel)"
        cur.execute("UPDATE location_master SET warehouse_name = 'Delhi DC' WHERE warehouse_code = 'WH2'")
        # explicit overwrite takes the Excel's name and site code, but still never blanks
        lm.upsert_warehouses(cur, recs, overwrite_names=True)
        cur.execute("SELECT warehouse_name, site_code FROM location_master WHERE warehouse_code = 'WH1'")
        assert cur.fetchone() == ("RENAMED IN EXCEL", "XXX")
        cur.execute("SELECT warehouse_name FROM location_master WHERE warehouse_code = 'WH2'")
        assert cur.fetchone()[0] == "Delhi DC"
    conn.close()


@pg
def test_script_loads_warehouses_stores_and_mapping_in_one_run(tmp_path):
    _rebuild_database()
    wh = _xlsx(tmp_path / "wh.xlsx", ["warehouse_code", "warehouse_name", "site_code", "warehouse_id", "site_type", "warehouse_type"],
               [["LDH-PUNJ", "PUNJLAND", "LDH", None, "Depo", None], ["ROM-YVT2", "PRISTINE", "ROM", None, "Depo", None]])
    st = _xlsx(tmp_path / "st.xlsx", ["store_code", "store_name"],
               [["LDHC000376", "BLINK COMMERCE PRIVATE LIMITED"], ["NAGC000251", "BLINK COMMERCE PRIVATE LIMITED"]])
    mp = _xlsx(tmp_path / "mp.xlsx", ["warehouse_code", "store_code"],
               [["LDH-PUNJ", "LDHC000376"], ["ROM-YVT2", "NAGC000251"], ["OLD-CODE", "NAGC000251"]])
    args = [sys.executable, str(SCRIPT), "--warehouses", wh, "--stores", st, "--mapping", mp]
    out = subprocess.run(args, capture_output=True, text=True, cwd=BACKEND)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "location_master: 2 added" in out.stdout
    assert "OLD-CODE" in out.stdout and "skipped" in out.stdout           # unknown warehouse is reported, not loaded
    conn = _conn()
    with conn.cursor() as cur:
        cur.execute("SELECT warehouse_code, store_code FROM warehouse_store_mapping ORDER BY 1")
        assert cur.fetchall() == [("LDH-PUNJ", "LDHC000376"), ("ROM-YVT2", "NAGC000251")]
        cur.execute("SELECT site_type FROM location_master WHERE warehouse_code = 'LDH-PUNJ'")
        assert cur.fetchone()[0] == "Depo"
    conn.close()
    again = subprocess.run(args, capture_output=True, text=True, cwd=BACKEND)
    assert "location_master: 0 added" in again.stdout and "0 added, 2 already there" in again.stdout
