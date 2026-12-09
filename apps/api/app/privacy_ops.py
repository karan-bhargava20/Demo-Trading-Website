"""Owner-only retention and deletion replay commands."""

import argparse
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

from app.accounts import set_account_scope
from app.trading import TradingService
from app.trading_rules import TradingError
from app.trading_store import locked_wallet

HASH = re.compile(r"[a-f0-9]{64}\Z")


def owner_url(variable: str, expected_host: str) -> str:
    url = os.environ[variable].replace("postgresql+psycopg://", "postgresql://", 1)
    info = conninfo_to_dict(url)
    if (not expected_host.endswith(".neon.tech") or "-pooler." in expected_host
            or info.get("host") != expected_host or info.get("dbname") != "neondb"
            or info.get("user") != "app_owner"
            or info.get("sslmode", "require") not in {"require", "verify-ca", "verify-full"}):
        raise ValueError("Expected the named direct Neon owner endpoint")
    return make_conninfo(url, connect_timeout=10, sslmode=info.get("sslmode", "require"))


def restore_url(source_host: str) -> str:
    host = os.environ["BACKUP_RESTORE_HOST"]
    if host == source_host or os.environ["BACKUP_RESTORE_CONFIRM_HOST"] != host:
        raise ValueError("Explicitly confirm a separate, disposable restore branch")
    return owner_url("BACKUP_RESTORE_URL", host)


def snapshot_markers(db: psycopg.Connection) -> dict[str, object]:
    marks = db.execute("SELECT user_hash FROM public.deletion_ledger ORDER BY user_hash").fetchall()
    return {"captured_at": datetime.now(UTC).isoformat(), "markers": [row[0] for row in marks]}


def apply_markers(db: psycopg.Connection, markers: list[str]) -> int:
    if any(not HASH.fullmatch(key) for key in markers):
        raise ValueError("Invalid deletion snapshot")
    result = db.execute("""
        DELETE FROM public.users
        WHERE public.fn_deletion_marker(deletion_key)=ANY(%s::text[])
        """, (markers,))
    return result.rowcount


def grants_match(db: psycopg.Connection) -> bool:
    row = db.execute("""
        SELECT has_table_privilege('app_server_ops','public.data_requests','SELECT')
            AND has_column_privilege('app_server_ops','public.data_requests','archive','UPDATE')
            AND NOT has_table_privilege('app_server_ops','public.data_requests','DELETE')
            AND NOT has_any_column_privilege('app_user_ops','public.data_requests','SELECT,INSERT,UPDATE')
            AND NOT EXISTS (
                SELECT 1 FROM (VALUES ('app_server_ops'),('app_user_ops')) AS roles(name)
                WHERE has_table_privilege(name,'public.deletion_ledger','SELECT,INSERT,UPDATE,DELETE')
                    OR has_table_privilege(name,'public.consent_proofs','SELECT,INSERT,UPDATE,DELETE')
                    OR has_function_privilege(name,'public.fn_privacy_retention()','EXECUTE')
            ) AND (SELECT relrowsecurity FROM pg_class WHERE oid='public.data_requests'::regclass)
        """).fetchone()
    return bool(row and row[0])


def expire_inactive(source: str) -> tuple[int, int]:
    """Use the normal account closure to cancel orders and close dormant margin positions."""
    with psycopg.connect(source, row_factory=dict_row) as db:
        due = db.execute("""
            SELECT id FROM public.users WHERE deleted_at IS NULL AND last_login<=now()-interval '18 months'
            AND inactivity_notice_at>=last_login AND inactivity_notice_at<=now()-interval '30 days'
            """).fetchall()
    expired = deferred = 0
    with psycopg.connect(source, row_factory=dict_row, autocommit=True) as db:
        for item in due:
            user = item["id"]
            try:
                with db.transaction():
                    set_account_scope(db, user)
                    locked_wallet(db, user)
                    eligible = db.execute("""
                        SELECT 1 FROM public.users WHERE id=%s AND deleted_at IS NULL
                            AND last_login<=now()-interval '18 months' FOR UPDATE
                        """, (user,)).fetchone()
                    if eligible:
                        TradingService().close_for_account_deletion(db, user, {})
                        db.execute("SELECT public.fn_account_deletion(%s)", (user,))
                        expired += 1
            except TradingError:
                deferred += 1
    return expired, deferred


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("purge", "snapshot", "reapply", "verify-grants", "check-source", "check-restore"))
    parser.add_argument("--file", type=Path)
    args = parser.parse_args()
    try:
        source_host = os.environ["BACKUP_SOURCE_HOST"]
        source = owner_url("DATABASE_URL_DIRECT", source_host)
        if args.operation == "check-source":
            return 0
        if args.operation == "check-restore":
            restore_url(source_host)
            return 0
        if args.operation == "verify-grants":
            with psycopg.connect(source) as db:
                valid = grants_match(db)
            print("Privacy runtime grants verified" if valid else "Privacy runtime grants differ from expectations")
            return int(not valid)
        if args.operation == "reapply":
            if args.file is None:
                parser.error("--file is required")
            snapshot = json.loads(args.file.read_text(encoding="utf-8"))
            age = datetime.now(UTC) - datetime.fromisoformat(snapshot["captured_at"])
            if not timedelta(0) <= age <= timedelta(hours=4):
                raise ValueError("A current authoritative deletion snapshot is required")
            if not isinstance(snapshot["markers"], list) or not all(isinstance(key, str) for key in snapshot["markers"]):
                raise ValueError("Invalid deletion snapshot")
            with psycopg.connect(restore_url(source_host)) as db:
                print(f"Deletion replay removed {apply_markers(db, snapshot['markers'])} restored accounts")
            return 0
        if args.operation == "purge":
            with psycopg.connect(source) as db:
                result = db.execute("SELECT public.fn_privacy_retention()").fetchone()
                assert result is not None
            expired, deferred = expire_inactive(source)
            print(f"Retention completed. Purged {result[0]}, marked {expired} inactive, deferred {deferred}.")
            return int(deferred != 0)
        if args.file is None:
            parser.error("--file is required")
        with psycopg.connect(source) as db:
            args.file.write_text(json.dumps(snapshot_markers(db)), encoding="utf-8")
        print("Deletion snapshot captured")
    except (psycopg.Error, OSError, ValueError, TypeError, KeyError):
        print("Privacy operation failed. Check the declared Neon branch, migration and inputs.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
