"""
document_data_direct.py  -  STANDALONE script (not part of the app).

Old DB  "Bisleri_01"        : 3 mfabric tables
New DB  "bisleri_ecosystem" : document_data

Flow:  Bisleri_01 mfabric tables  ->  (same filtering / aggregation as csv_to_DB.py)  ->  bisleri_ecosystem.document_data
Bisleri_01.document_data is NOT used and NOT touched.

Run (from bisleri-backend, env active):
    python document_data_direct.py                 run once
    python document_data_direct.py --every 600     run now, then every 600 seconds (Ctrl+C to stop)
    python document_data_direct.py --dryrun        read + count only, writes NOTHING

Connection settings come from the same .env as csv_to_DB.py (DB_USER, DB_PASSWORD, DB_HOST, DB_PORT).
The database names are fixed below on purpose, so a leftover "DB_NAME" in the terminal can never point
the script at the wrong database. Override only if needed with SRC_DB_NAME / TGT_DB_NAME in .env.
Optional: SRC_DB_HOST, SRC_DB_PORT, SRC_DB_USER, SRC_DB_PASSWORD if the old DB is on a different server.

Log: document_data_direct_log.txt (appended, never overwritten) + screen.
"""
import argparse
import logging
import os
import sys
import time
from datetime import datetime

from dotenv import load_dotenv
from psycopg2.extras import execute_values
from sqlalchemy import create_engine, text

load_dotenv()

DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")

SRC = dict(
    user=os.getenv("SRC_DB_USER", DB_USER),
    password=os.getenv("SRC_DB_PASSWORD", DB_PASSWORD),
    host=os.getenv("SRC_DB_HOST", DB_HOST),
    port=os.getenv("SRC_DB_PORT", DB_PORT),
    name=os.getenv("SRC_DB_NAME", "Bisleri_01"),
)
TGT = dict(
    user=DB_USER, password=DB_PASSWORD, host=DB_HOST, port=DB_PORT,
    name=os.getenv("TGT_DB_NAME", "bisleri_ecosystem"),
)

CHUNK = 5000

# ---------------------------------------------------------------------------
# Logging (append mode so history is kept; also printed on screen)
# ---------------------------------------------------------------------------
LOG_FILE = "document_data_direct_log.txt"
log = logging.getLogger("document_data_direct")
log.setLevel(logging.INFO)
log.propagate = False
if not log.handlers:
    fmt = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    fh = logging.FileHandler(LOG_FILE, mode="a", encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    log.addHandler(fh)
    log.addHandler(sh)


def make_engine(c):
    return create_engine(
        f"postgresql+psycopg2://{c['user']}:{c['password']}@{c['host']}:{c['port']}/{c['name']}",
        connect_args={"options": "-c timezone=UTC"},
        pool_pre_ping=True,
    )


# ---------------------------------------------------------------------------
# Source queries: identical rules to csv_to_DB.py, but they only SELECT
# (a cross-database INSERT ... SELECT is not possible in PostgreSQL).
# {SRC_TABLE} and the column lists differ per table; the PPJRTWMRT / BIS pairing
# logic is unchanged.
# ---------------------------------------------------------------------------
def _query(src_table, src_cols, agg_cols, out_cols):
    return f"""
        WITH source_data AS (
            SELECT DISTINCT ON (document_no, linenum)
                document_no, linenum, itemid, site, document_type, document_date,
                {src_cols}
            FROM {src_table}
            ORDER BY document_no, linenum
        ),
        bis_items AS (
            SELECT document_no, linenum, itemid, total_quantity,
                   ROW_NUMBER() OVER (PARTITION BY document_no, total_quantity ORDER BY linenum) AS bis_rn
            FROM source_data
            WHERE itemid LIKE 'BIS-20LTR01%' OR itemid LIKE 'BISW-20LTR01%'
        ),
        matched_ppjrtwmrt AS (
            SELECT p.document_no, p.linenum,
                   ROW_NUMBER() OVER (PARTITION BY p.document_no, p.total_quantity ORDER BY p.linenum) AS ppjr_rn
            FROM source_data p
            WHERE p.itemid = 'PPJRTWMRT'
              AND EXISTS (SELECT 1 FROM bis_items b
                          WHERE b.document_no = p.document_no AND b.total_quantity = p.total_quantity)
        ),
        skip_list AS (
            SELECT DISTINCT m.document_no, m.linenum
            FROM matched_ppjrtwmrt m
            INNER JOIN bis_items b ON b.document_no = m.document_no AND b.bis_rn = m.ppjr_rn
            INNER JOIN source_data s ON s.document_no = m.document_no AND s.linenum = m.linenum
            WHERE s.total_quantity = b.total_quantity
        ),
        filtered AS (
            SELECT s.* FROM source_data s
            WHERE NOT EXISTS (SELECT 1 FROM skip_list sl
                              WHERE sl.document_no = s.document_no AND sl.linenum = s.linenum)
        ),
        aggregated AS (
            SELECT document_no, site, document_type,
                   MAX(document_date) AS document_date,
                   {agg_cols}
                   SUM(COALESCE(total_quantity, 0)) AS total_quantity
            FROM filtered
            GROUP BY document_no, site, document_type
        )
        SELECT {out_cols}, total_quantity::text AS total_quantity
        FROM aggregated
    """


TRANSPORTER = "COALESCE(NULLIF(TRIM(MAX(CASE WHEN transporter_name IS NOT NULL THEN transporter_name END)), ''), NULL) AS transporter_name,"

JOBS = [
    {
        "label": "DeliveryChallan",
        "source_table": "mfabric_deliverychallan_data",
        "columns": ["site", "document_type", "document_no", "document_date", "e_way_bill_no",
                    "transporter_name", "vehicle_no", "irn_no", "route_no", "customer_code",
                    "customer_name", "total_quantity"],
        "sql": _query(
            "mfabric_deliverychallan_data",
            "e_way_bill_no, transporter_name, vehicle_no, irn_no, route_no, customer_code, customer_name, total_quantity",
            "NULLIF(TRIM(MAX(e_way_bill_no)), '') AS e_way_bill_no, " + TRANSPORTER +
            " NULLIF(TRIM(MAX(vehicle_no)), '') AS vehicle_no, NULLIF(TRIM(MAX(irn_no)), '') AS irn_no,"
            " NULLIF(TRIM(MAX(route_no)), '') AS route_no, MAX(customer_code) AS customer_code,"
            " MAX(customer_name) AS customer_name,",
            "site, document_type, document_no, document_date, e_way_bill_no, transporter_name, vehicle_no,"
            " irn_no, route_no, customer_code, customer_name",
        ),
    },
    {
        "label": "Invoice",
        "source_table": "mfabric_invoice_data",
        "columns": ["site", "document_type", "document_no", "document_date", "e_way_bill_no",
                    "transporter_name", "vehicle_no", "irn_no", "customer_code", "customer_name",
                    "total_quantity"],
        "sql": _query(
            "mfabric_invoice_data",
            "e_way_bill_no, transporter_name, vehicle_no, irn_no, customer_code, customer_name, total_quantity",
            "MAX(e_way_bill_no) AS e_way_bill_no, " + TRANSPORTER +
            " NULLIF(TRIM(MAX(vehicle_no)), '') AS vehicle_no, NULLIF(TRIM(MAX(irn_no)), '') AS irn_no,"
            " MAX(customer_code) AS customer_code, MAX(customer_name) AS customer_name,",
            "site, document_type, document_no, document_date, e_way_bill_no, transporter_name, vehicle_no,"
            " irn_no, customer_code, customer_name",
        ),
    },
    {
        "label": "Transfer",
        "source_table": "mfabric_transferorder_rgp_data",
        "columns": ["site", "document_type", "document_no", "document_date", "e_way_bill_no",
                    "transporter_name", "vehicle_no", "irn_no", "from_warehouse_code",
                    "to_warehouse_code", "route_code", "direct_dispatch", "sub_document_type",
                    "salesman", "total_quantity"],
        "sql": _query(
            "mfabric_transferorder_rgp_data",
            "e_way_bill_no, transporter_name, vehicle_no, irn_no, from_warehouse_code, to_warehouse_code,"
            " route_code, direct_dispatch, sub_document_type, salesman, total_quantity",
            "NULLIF(TRIM(MAX(e_way_bill_no)), '') AS e_way_bill_no, " + TRANSPORTER +
            " NULLIF(TRIM(MAX(vehicle_no)), '') AS vehicle_no, NULLIF(TRIM(MAX(irn_no)), '') AS irn_no,"
            " MAX(from_warehouse_code) AS from_warehouse_code, MAX(to_warehouse_code) AS to_warehouse_code,"
            " MAX(route_code) AS route_code, MAX(direct_dispatch) AS direct_dispatch,"
            " MAX(sub_document_type) AS sub_document_type, MAX(salesman) AS salesman,",
            "site, document_type, document_no, document_date, e_way_bill_no, transporter_name, vehicle_no,"
            " irn_no, from_warehouse_code, to_warehouse_code, route_code, direct_dispatch,"
            " sub_document_type, salesman",
        ),
    },
]


def upsert_sql(columns):
    cols = ", ".join(columns)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in columns if c != "document_no")
    # gate_entry_no and every column not listed here are left untouched on conflict.
    return (f"INSERT INTO document_data ({cols}) VALUES %s "
            f"ON CONFLICT (document_no) DO UPDATE SET {updates} "
            f"RETURNING (xmax = 0) AS inserted")


def run_job(src_engine, tgt_engine, job, dryrun):
    label = job["label"]
    with src_engine.connect() as sc:
        exists = sc.execute(text("SELECT to_regclass(:t)"), {"t": job["source_table"]}).scalar()
        if not exists:
            log.error(f"X {label}: source table {job['source_table']} does not exist in {SRC['name']}")
            return 0, 0, 0
        src_rows = sc.execute(text(f"SELECT COUNT(*) FROM {job['source_table']}")).scalar()
        if not src_rows:
            log.warning(f"! {label}: source table is empty - skipped")
            return 0, 0, 0

        total = inserted = updated = 0
        sql = upsert_sql(job["columns"])
        stream = sc.execution_options(stream_results=True).execute(text(job["sql"]))

        if dryrun:
            while True:
                rows = stream.fetchmany(CHUNK)
                if not rows:
                    break
                total += len(rows)
            log.info(f"[DRYRUN] {label}: {src_rows} source rows -> {total} documents (nothing written)")
            return total, 0, 0

        # One transaction per table: either all documents of this table are saved or none.
        raw = tgt_engine.raw_connection()
        try:
            cur = raw.cursor()
            cur.execute("SET TIME ZONE 'UTC'")
            while True:
                rows = stream.fetchmany(CHUNK)
                if not rows:
                    break
                res = execute_values(cur, sql, [tuple(r) for r in rows], page_size=CHUNK, fetch=True)
                total += len(rows)
                inserted += sum(1 for r in res if r[0])
                updated += sum(1 for r in res if not r[0])
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            raw.close()

        log.info(f"OK {label}: {src_rows} source rows -> {total} documents: {inserted} inserted, {updated} updated")
        return total, inserted, updated


def run_once(dryrun=False):
    started = time.time()
    log.info("=" * 60)
    log.info(f"START  {SRC['name']} (mfabric tables)  ->  {TGT['name']}.document_data" + ("   [DRYRUN]" if dryrun else ""))
    src_engine, tgt_engine = make_engine(SRC), make_engine(TGT)
    try:
        # Safety: refuse to run if both names point to the same database.
        if (SRC["name"], SRC["host"], str(SRC["port"])) == (TGT["name"], TGT["host"], str(TGT["port"])):
            log.error("Source and target are the same database - stopping.")
            return False

        with tgt_engine.connect() as tc:
            if not tc.execute(text("SELECT to_regclass('document_data')")).scalar():
                log.error(f"document_data does not exist in {TGT['name']} - stopping.")
                return False
            before = tc.execute(text("SELECT COUNT(*) FROM document_data")).scalar()
        log.info(f"Target document_data rows before: {before}")

        ok = True
        grand_ins = grand_upd = 0
        for job in JOBS:
            try:
                _, ins, upd = run_job(src_engine, tgt_engine, job, dryrun)
                grand_ins += ins
                grand_upd += upd
            except Exception as e:
                ok = False
                log.error(f"X {job['label']} FAILED (this table rolled back, others unaffected): {e}")

        if not dryrun:
            with tgt_engine.connect() as tc:
                after = tc.execute(text("SELECT COUNT(*) FROM document_data")).scalar()
            log.info(f"Target document_data rows after: {after}  (inserted {grand_ins}, updated {grand_upd})")
        log.info(f"DONE in {time.time() - started:.1f}s - " + ("all tables OK" if ok else "WITH ERRORS, see above"))
        return ok
    except Exception as e:
        log.error(f"Run failed: {e}")
        return False
    finally:
        src_engine.dispose()
        tgt_engine.dispose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Bisleri_01 mfabric tables -> bisleri_ecosystem.document_data")
    ap.add_argument("--every", type=int, default=0, metavar="SECONDS", help="repeat every N seconds (0 = run once)")
    ap.add_argument("--dryrun", action="store_true", help="read and count only, write nothing")
    args = ap.parse_args()

    if not args.every:
        sys.exit(0 if run_once(args.dryrun) else 1)

    log.info(f"Loop mode: every {args.every} seconds. Press Ctrl+C to stop.")
    try:
        while True:
            run_once(args.dryrun)  # errors are logged; the loop keeps going
            log.info(f"Next run at {datetime.fromtimestamp(time.time() + args.every):%H:%M:%S}")
            time.sleep(args.every)
    except KeyboardInterrupt:
        log.info("Stopped by user.")
