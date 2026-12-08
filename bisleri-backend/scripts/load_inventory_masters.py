"""
Load the Blinkit Inventory Portal masters into bisleri_ecosystem (26 Nov 2026).

  --warehouses Bisleri_Warehouse_Master.xlsx -> location_master (8 Dec 2026: adds the new
                                    site_type and warehouse_type columns; see below)
  --items  FG_Item_Master.xlsx   -> item_master (upsert on item_number)
  --stores Blinkit_Stores.xlsx   -> blinkit_store_master (upsert on store_code)
  --mapping Warehouse_Store_Mapping.xlsx -> warehouse_store_mapping (which BIPL
                                    warehouse serves which Blinkit store)

Needs the inventory migrations (alembic upgrade head) first. Load the items and
stores BEFORE (or in the same run as) the mapping: every warehouse code must be
in location_master and every store code in the store master. Safe to run again:
existing rows are updated, nothing is deleted. Use --dry-run to only check the
files and print what would happen.

Warehouse Excel columns (first sheet, row 1 = headers; either the database names or the client's
  Excel names work): warehouse_code | warehouse_name | site_code | site_type | warehouse_type
  (client names: Warehouse | Name | Site | Site Type | Warehouse type). warehouse_id is never touched.
  Needs the migration f7b2d9c4a1e8 (alembic upgrade head). Existing warehouses keep their name and
  site_code (gate entry and gate pass use them); only site_type / warehouse_type are filled in and a
  blank in the Excel never wipes a value. New warehouses are added in full. Nothing is deleted.
  Add --overwrite-names to also take name and site_code from the Excel (the differences are always
  printed first).
Item Excel columns (first sheet, row 1 = headers, as in FG_Item_Master.xlsx):
  Item number | Product name | Search name | Product type | Product subtype |
  Product service type | Product dimension groups | Product lifecycle state |
  Packing group | Item group
Store Excel columns: Store Code | Store Name   (create a blank one with
  --stores-template Blinkit_Stores.xlsx)
Mapping Excel columns: Warehouse Code | Store Code   (one row per pair; a
  warehouse can appear many times and so can a store). The mapping is ADDED to
  what is already there; nothing is removed (use User Management > Warehouse &
  Stores to remove a pair).

Run from the bisleri-backend folder:
    python scripts/load_inventory_masters.py --items "C:\\path\\FG_Item_Master.xlsx" --dry-run
    python scripts/load_inventory_masters.py --items FG_Item_Master.xlsx --stores Blinkit_Stores.xlsx
    python scripts/load_inventory_masters.py --mapping Warehouse_Store_Mapping.xlsx --dry-run
"""
import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

# Excel header (normalised) -> item_master column, max length
ITEM_COLUMNS = {
    "itemnumber": ("item_number", 255),
    "productname": ("product_name", 255),
    "searchname": ("search_name", 255),
    "producttype": ("product_type", 255),
    "productsubtype": ("product_subtype", 255),
    "productservicetype": ("product_service_type", 100),
    "productdimensiongroups": ("product_dimension_group", 50),
    "productdimensiongroup": ("product_dimension_group", 50),
    "productlifecyclestate": ("product_lifecycle_state", 50),
    "packinggroup": ("packing_group", 100),
    "itemgroup": ("item_group", 20),
}
MAPPING_COLUMNS = {
    "warehousecode": ("warehouse_code", 50),
    "biplwarehousecode": ("warehouse_code", 50),
    "storecode": ("store_code", 50),
    "blinkitstorecode": ("store_code", 50),
}
WAREHOUSE_COLUMNS = {
    "warehousecode": ("warehouse_code", 50),
    "warehouse": ("warehouse_code", 50),
    "warehousename": ("warehouse_name", 255),
    "name": ("warehouse_name", 255),
    "sitecode": ("site_code", 50),
    "site": ("site_code", 50),
    "sitetype": ("site_type", 50),
    "warehousetype": ("warehouse_type", 50),
}
STORE_COLUMNS = {
    "storecode": ("store_code", 50),
    "storename": ("store_name", 255),
}


def _norm(h):
    return re.sub(r"[^a-z]", "", str(h or "").lower())


def _cell(v):
    if v is None:
        return None
    s = str(v).strip()          # kept exactly as in the Excel (no space squeezing)
    return s or None


def read_sheet(path, mapping, key):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = next(rows, None) or []
    idx = {}
    for i, h in enumerate(header):
        m = mapping.get(_norm(h))
        if m and m[0] not in idx:
            idx[m[0]] = (i, m[1])
    if key not in idx:
        raise SystemExit(f"{os.path.basename(path)}: no '{key.replace('_', ' ').title()}' column found in row 1.")
    out, problems, seen = [], [], {}
    for rnum, r in enumerate(rows, start=2):
        if not r or all(v is None or str(v).strip() == "" for v in r):
            continue
        rec = {}
        for col, (i, maxlen) in idx.items():
            v = _cell(r[i]) if i < len(r) else None
            if v and len(v) > maxlen:
                problems.append(f"row {rnum}: {col} longer than {maxlen} characters — cut")
                v = v[:maxlen]
            rec[col] = v
        k = rec.get(key)
        if not k:
            problems.append(f"row {rnum}: {key} is empty — skipped")
            continue
        if key == "store_code":
            k = rec[key] = k.upper()
        if k in seen:
            problems.append(f"row {rnum}: {key} '{k}' repeats row {seen[k]} — the later row wins")
            out = [x for x in out if x[key] != k]
        seen[k] = rnum
        out.append(rec)
    return out, problems, sorted(idx)


def read_mapping(path):
    """(pairs, problems) from the mapping Excel — two columns, one pair per row."""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    rows = wb.worksheets[0].iter_rows(values_only=True)
    header = next(rows, None) or []
    idx = {}
    for i, h in enumerate(header):
        m = MAPPING_COLUMNS.get(_norm(h))
        if m and m[0] not in idx:
            idx[m[0]] = i
    for need in ("warehouse_code", "store_code"):
        if need not in idx:
            raise SystemExit(f"{os.path.basename(path)}: no '{need.replace('_', ' ').title()}' column found in row 1.")
    pairs, problems, seen = [], [], set()
    for rnum, r in enumerate(rows, start=2):
        if not r or all(v is None or str(v).strip() == "" for v in r):
            continue
        w = _cell(r[idx["warehouse_code"]]) if idx["warehouse_code"] < len(r) else None
        s = _cell(r[idx["store_code"]]) if idx["store_code"] < len(r) else None
        if not w or not s:
            problems.append(f"row {rnum}: warehouse code or store code is empty - skipped")
            continue
        pair = (w, s.upper())
        if pair in seen:
            problems.append(f"row {rnum}: {pair[0]} / {pair[1]} is repeated - ignored")
            continue
        seen.add(pair)
        pairs.append(pair)
    return pairs, problems


def upsert(cur, table, key, recs, cols):
    from psycopg2.extras import execute_values
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != key)
    cur.execute(f"SELECT {key} FROM {table}")
    existing = {r[0] for r in cur.fetchall()}
    execute_values(
        cur,
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES %s ON CONFLICT ({key}) DO UPDATE SET {sets}",
        [tuple(r.get(c) for c in cols) for r in recs],
    )
    new = sum(1 for r in recs if r[key] not in existing)
    return new, len(recs) - new


def upsert_warehouses(cur, recs, overwrite_names):
    """location_master upsert. Returns (added, updated, differences, filled): differences are tuples
    (warehouse_code, field, database value, Excel value) for existing warehouses whose name / site_code
    differ from the Excel; filled counts existing warehouses whose BLANK name / site_code was filled
    from the Excel (a blank is never kept over a real value)."""
    from psycopg2.extras import execute_values
    cur.execute("SELECT warehouse_code, warehouse_name, site_code FROM location_master")
    existing = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    diffs, filled = [], 0
    for r in recs:
        old = existing.get(r["warehouse_code"])
        if old:
            for label, o, n in (("name", old[0], r.get("warehouse_name")), ("site_code", old[1], r.get("site_code"))):
                if n and (o or "") != n:
                    if o or overwrite_names:
                        diffs.append((r["warehouse_code"], label, o or "", n))
                    else:
                        filled += 1
    if overwrite_names:
        name_sql = "COALESCE(EXCLUDED.warehouse_name, location_master.warehouse_name)"
        site_sql = "COALESCE(EXCLUDED.site_code, location_master.site_code)"
    else:
        name_sql = "COALESCE(NULLIF(location_master.warehouse_name, ''), EXCLUDED.warehouse_name)"
        site_sql = "COALESCE(NULLIF(location_master.site_code, ''), EXCLUDED.site_code)"
    cols = ["warehouse_code", "warehouse_name", "site_code", "site_type", "warehouse_type"]
    execute_values(
        cur,
        f"INSERT INTO location_master ({', '.join(cols)}) VALUES %s "
        f"ON CONFLICT (warehouse_code) DO UPDATE SET warehouse_name = {name_sql}, site_code = {site_sql}, "
        "site_type = COALESCE(EXCLUDED.site_type, location_master.site_type), "
        "warehouse_type = COALESCE(EXCLUDED.warehouse_type, location_master.warehouse_type)",
        [tuple(r.get(c) for c in cols) for r in recs],
    )
    new = sum(1 for r in recs if r["warehouse_code"] not in existing)
    return new, len(recs) - new, diffs, filled


def stores_template(path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook(); ws = wb.active; ws.title = "Blinkit Stores"
    ws.append(["Store Code", "Store Name"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="0F6B46")
    ws.column_dimensions["A"].width = 18; ws.column_dimensions["B"].width = 40
    wb.save(path)
    print(f"Blank store template written: {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--warehouses", help="Bisleri warehouse master Excel (location_master)")
    ap.add_argument("--overwrite-names", action="store_true",
                    help="with --warehouses: also replace warehouse name and site_code of existing warehouses")
    ap.add_argument("--items", help="FG_Item_Master.xlsx")
    ap.add_argument("--stores", help="Blinkit stores Excel (Store Code, Store Name)")
    ap.add_argument("--mapping", help="Warehouse and store mapping Excel (Warehouse Code, Store Code)")
    ap.add_argument("--dry-run", action="store_true", help="check the files only, change nothing")
    ap.add_argument("--stores-template", metavar="FILE", help="write a blank stores Excel and stop")
    args = ap.parse_args()
    if args.stores_template:
        stores_template(args.stores_template)
        return
    if not args.warehouses and not args.items and not args.stores and not args.mapping:
        ap.error("give --warehouses, --items, --stores and/or --mapping")

    wh_job = None
    if args.warehouses:
        recs, probs, cols = read_sheet(args.warehouses, WAREHOUSE_COLUMNS, "warehouse_code")
        wh_job = (recs, probs, cols)
        print(f"{os.path.basename(args.warehouses)}: {len(recs)} row(s) for location_master (columns: {', '.join(cols)})")
        for p in probs[:50]:
            print(f"  ! {p}")
        if len(probs) > 50:
            print(f"  ... and {len(probs) - 50} more")

    jobs = []
    if args.items:
        recs, probs, cols = read_sheet(args.items, ITEM_COLUMNS, "item_number")
        jobs.append(("item_master", "item_number", recs, probs, cols, args.items))
    if args.stores:
        recs, probs, cols = read_sheet(args.stores, STORE_COLUMNS, "store_code")
        jobs.append(("blinkit_store_master", "store_code", recs, probs, cols, args.stores))

    mapping = None
    if args.mapping:
        mapping = read_mapping(args.mapping)
        print(f"{os.path.basename(args.mapping)}: {len(mapping[0])} pair(s) for warehouse_store_mapping")
        for p in mapping[1][:50]:
            print(f"  ! {p}")
        if len(mapping[1]) > 50:
            print(f"  ... and {len(mapping[1]) - 50} more")

    for table, key, recs, probs, cols, path in jobs:
        print(f"{os.path.basename(path)}: {len(recs)} row(s) for {table} (columns: {', '.join(cols)})")
        for p in probs[:50]:
            print(f"  ! {p}")
        if len(probs) > 50:
            print(f"  ... and {len(probs) - 50} more")
    if args.dry_run:
        print("Dry run — nothing written.")
        return

    import psycopg2
    from app.config import settings
    conn = psycopg2.connect(host=settings.DB_HOST, port=settings.DB_PORT, user=settings.DB_USER,
                            password=settings.DB_PASSWORD, dbname=settings.DB_NAME)
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.blinkit_store_master') IS NOT NULL")
            if not cur.fetchone()[0]:
                raise SystemExit("blinkit_store_master does not exist — run 'alembic upgrade head' first.")
            if wh_job and wh_job[0]:
                cur.execute("SELECT COUNT(*) FROM information_schema.columns WHERE table_name = 'location_master' "
                            "AND column_name IN ('site_type', 'warehouse_type')")
                if cur.fetchone()[0] != 2:
                    raise SystemExit("location_master has no site_type / warehouse_type yet - run 'alembic upgrade head' first.")
                new, upd, diffs, filled = upsert_warehouses(cur, wh_job[0], args.overwrite_names)
                print(f"location_master: {new} added, {upd} already there (site_type / warehouse_type filled in).")
                if filled:
                    print(f"  {filled} blank name / site_code in the database filled from the Excel.")
                if diffs:
                    state = "REPLACED" if args.overwrite_names else "left as they are in the database"
                    by_field = {f: sum(1 for d in diffs if d[1] == f) for f in ("name", "site_code")}
                    print(f"  {len(diffs)} difference(s) ({by_field['name']} name, {by_field['site_code']} site_code), {state}.")
                    import csv
                    report = os.path.join(os.getcwd(), "location_master_differences.csv")
                    with open(report, "w", newline="", encoding="utf-8-sig") as fh:
                        w = csv.writer(fh)
                        w.writerow(["warehouse_code", "field", "database_value", "excel_value"])
                        w.writerows(diffs)
                    print(f"  Full list written to {report}")
            for table, key, recs, _, cols, _ in jobs:
                if not recs:
                    continue
                new, upd = upsert(cur, table, key, recs, cols)
                print(f"{table}: {new} added, {upd} updated.")
            if mapping and mapping[0]:
                cur.execute("SELECT warehouse_code FROM location_master")
                wh_ok = {r[0] for r in cur.fetchall()}
                cur.execute("SELECT store_code FROM blinkit_store_master")
                st_ok = {r[0] for r in cur.fetchall()}
                good = [(w, s) for (w, s) in mapping[0] if w in wh_ok and s in st_ok]
                for (w, s) in mapping[0]:
                    if w not in wh_ok:
                        print(f"  ! warehouse '{w}' is not in location_master - pair with {s} skipped")
                    elif s not in st_ok:
                        print(f"  ! store '{s}' is not in blinkit_store_master - pair with {w} skipped")
                if good:
                    from psycopg2.extras import execute_values
                    cur.execute("SELECT COUNT(*) FROM warehouse_store_mapping")
                    before = cur.fetchone()[0]
                    execute_values(cur, "INSERT INTO warehouse_store_mapping (warehouse_code, store_code, created_by) "
                                        "VALUES %s ON CONFLICT DO NOTHING", [(w, s, "excel-load") for (w, s) in good])
                    cur.execute("SELECT COUNT(*) FROM warehouse_store_mapping")
                    added = cur.fetchone()[0] - before
                    print(f"warehouse_store_mapping: {added} added, {len(good) - added} already there.")
        print("Done.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
