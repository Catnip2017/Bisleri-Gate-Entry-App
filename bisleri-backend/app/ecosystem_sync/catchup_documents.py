# app/ecosystem_sync/catchup_documents.py
#
# Standalone script — finds days on which Bisleri_01.document_data and
# bisleri_ecosystem.document_data hold a different number of rows, and copies
# those days across (INSERT ... ON CONFLICT DO UPDATE, so re-running is safe).
#
# Why it exists: the scheduled ecosystem sync only looks at the last 7 days,
# so a document that reached Bisleri_01 late with an older document_date is
# never picked up. This script compares row counts per day over ALL history
# (two small GROUP BY queries, no big download) and then copies only the days
# that differ, one day at a time, so memory stays small and every finished day
# stays saved even if a later day fails.
#
# Bisleri_01 is only ever read (the source connection is read-only).
#
# Run from bisleri-backend (conda env watsonx):
#   python -m app.ecosystem_sync.catchup_documents                 dry run, copies nothing
#   python -m app.ecosystem_sync.catchup_documents --apply         copy the missing rows
#   python -m app.ecosystem_sync.catchup_documents --since 2026-01-01   only look from that date
import argparse
import logging
from datetime import date, datetime, timedelta

from app.ecosystem_sync.connections import get_source_connection, get_target_connection
from app.ecosystem_sync.incremental_sync import DOCUMENT_DATA_COLUMNS
from app.ecosystem_sync.upsert import upsert_rows

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def day_counts(conn):
    """{document day (date, or None when document_date is empty): row count}"""
    with conn.cursor() as cur:
        cur.execute("SELECT document_date::date, count(*) FROM document_data GROUP BY 1")
        return {day: n for day, n in cur.fetchall()}


def find_differing_days(source_counts, target_counts, since=None):
    """Days whose row count differs. Returns [(day, source_n, target_n)], oldest first,
    the undated group (None) last."""
    days = set(source_counts) | set(target_counts)
    if since is not None:
        days = {d for d in days if d is not None and d >= since}
    rows = []
    for d in days:
        s, t = source_counts.get(d, 0), target_counts.get(d, 0)
        if s != t:
            rows.append((d, s, t))
    rows.sort(key=lambda r: (r[0] is None, r[0] or date.min))
    return rows


def _fetch_day(source_conn, day):
    columns = ", ".join(DOCUMENT_DATA_COLUMNS)
    with source_conn.cursor() as cur:
        if day is None:
            cur.execute(f"SELECT {columns} FROM document_data WHERE document_date IS NULL")
        else:
            start = datetime(day.year, day.month, day.day)
            cur.execute(
                f"SELECT {columns} FROM document_data WHERE document_date >= %s AND document_date < %s",
                (start, start + timedelta(days=1)),
            )
        return cur.fetchall()


def copy_days(source_conn, target_conn, differing):
    """Copy each differing day, committing after every day."""
    total_in = total_up = 0
    for day, s, t in differing:
        rows = _fetch_day(source_conn, day)
        inserted, updated = upsert_rows(target_conn, "document_data", DOCUMENT_DATA_COLUMNS, "document_no", rows)
        target_conn.commit()
        total_in += inserted
        total_up += updated
        logger.info("%s: source %d, target was %d -> +%d inserted, ~%d updated",
                    day if day is not None else "(no date)", s, t, inserted, updated)
    return total_in, total_up


def main():
    parser = argparse.ArgumentParser(description="Copy document_data days that differ between Bisleri_01 and bisleri_ecosystem.")
    parser.add_argument("--apply", action="store_true", help="really copy (default is a dry run that only reports)")
    parser.add_argument("--since", type=date.fromisoformat, default=None, metavar="YYYY-MM-DD",
                        help="only compare days on or after this date")
    args = parser.parse_args()

    source_conn = get_source_connection()
    target_conn = get_target_connection()
    try:
        differing = find_differing_days(day_counts(source_conn), day_counts(target_conn), args.since)
        if not differing:
            logger.info("document_data matches day by day - nothing to copy.")
            return
        missing = sum(max(s - t, 0) for _, s, t in differing)
        logger.info("%d day(s) differ (about %d rows missing in bisleri_ecosystem):", len(differing), missing)
        for day, s, t in differing:
            logger.info("  %s  Bisleri_01=%d  bisleri_ecosystem=%d", day if day is not None else "(no date)", s, t)
        if not args.apply:
            logger.info("DRY RUN - nothing copied. Run again with --apply to copy these days.")
            return
        inserted, updated = copy_days(source_conn, target_conn, differing)
        logger.info("Done: +%d inserted, ~%d updated.", inserted, updated)
    except Exception:
        target_conn.rollback()
        logger.exception("Catch-up failed - days already logged above are saved; re-run to continue.")
        raise
    finally:
        source_conn.close()
        target_conn.close()


if __name__ == "__main__":
    main()
