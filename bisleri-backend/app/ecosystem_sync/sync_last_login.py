# app/ecosystem_sync/sync_last_login.py
#
# Standalone script — brings users' last_login from Bisleri_01 into
# bisleri_ecosystem for people who kept using the old app after the user list
# was copied (point #45), so dormant-account reviews don't wrongly flag them.
#
# Rules (all enforced in code, and again in the UPDATE itself):
#   * only last_login is touched - nothing else on the user changes
#   * only users that already exist in bisleri_ecosystem are updated
#   * a date is only ever moved FORWARD; a newer or equal last_login in
#     bisleri_ecosystem is never overwritten
#   * users that exist only in Bisleri_01 are listed, never created
#   * Bisleri_01 is only read (read-only connection)
#
# Run from bisleri-backend (conda env watsonx):
#   python -m app.ecosystem_sync.sync_last_login            dry run, changes nothing
#   python -m app.ecosystem_sync.sync_last_login --apply    update last_login
import argparse
import logging

from app.ecosystem_sync.connections import get_source_connection, get_target_connection

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def plan_last_login_updates(source_rows, target_rows):
    """source_rows / target_rows: [(username, last_login)].
    Returns (updates, only_in_source): updates = [(username, old, new)] where new is
    later than old (or old is empty); only_in_source = usernames missing in target."""
    target = {u: ll for u, ll in target_rows}
    updates, only_in_source = [], []
    for username, new in source_rows:
        if new is None:
            continue
        if username not in target:
            only_in_source.append(username)
            continue
        old = target[username]
        if old is None or new > old:
            updates.append((username, old, new))
    updates.sort(key=lambda r: r[0].lower())
    return updates, sorted(only_in_source, key=str.lower)


def main():
    parser = argparse.ArgumentParser(description="Copy newer last_login values from Bisleri_01 into bisleri_ecosystem.")
    parser.add_argument("--apply", action="store_true", help="really update (default is a dry run that only reports)")
    args = parser.parse_args()

    source_conn = get_source_connection()
    target_conn = get_target_connection()
    try:
        with source_conn.cursor() as cur:
            cur.execute("SELECT username, last_login FROM users_master")
            source_rows = cur.fetchall()
        with target_conn.cursor() as cur:
            cur.execute("SELECT username, last_login FROM users_master")
            target_rows = cur.fetchall()

        updates, only_in_source = plan_last_login_updates(source_rows, target_rows)
        logger.info("%d user(s) have a newer last_login in Bisleri_01:", len(updates))
        for username, old, new in updates:
            logger.info("  %-22s %s -> %s", username, old or "(never)", new)
        if only_in_source:
            logger.info("Only in Bisleri_01 (not created here): %s", ", ".join(only_in_source))

        if not args.apply:
            logger.info("DRY RUN - nothing changed. Run again with --apply to update these users.")
            return
        changed = 0
        with target_conn.cursor() as cur:
            for username, _old, new in updates:
                cur.execute(
                    "UPDATE users_master SET last_login = %s "
                    "WHERE username = %s AND (last_login IS NULL OR last_login < %s)",
                    (new, username, new),
                )
                changed += cur.rowcount
        target_conn.commit()
        logger.info("Done: last_login updated for %d user(s).", changed)
    except Exception:
        target_conn.rollback()
        logger.exception("last_login sync failed - nothing was changed.")
        raise
    finally:
        source_conn.close()
        target_conn.close()


if __name__ == "__main__":
    main()
