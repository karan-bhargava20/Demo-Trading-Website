"""Measure an idle or synthetic pending-order window against staging Neon."""

import argparse
import os
import time
from datetime import UTC, datetime

import psycopg

ROLE_URLS = {
    "app_server_ops": "DATABASE_URL",
    "app_user_ops": "DATABASE_URL_USER_OPS",
}
RECONCILE_SECONDS = 900


class ProbeError(Exception):
    """A diagnostic safe to show without connection details."""


def database_failure(error: psycopg.Error) -> str:
    message = str(error).lower()
    if error.sqlstate == "28P01" or "password authentication failed" in message:
        return "password authentication failed"
    if "channel binding" in message or "ssl" in message or "tls" in message:
        return "TLS or channel binding negotiation failed"
    if "timeout" in message or "timed out" in message:
        return "connection timed out"
    if "could not translate host name" in message or "getaddrinfo" in message:
        return "could not resolve the database host"
    if error.sqlstate and error.sqlstate.isalnum() and len(error.sqlstate) == 5:
        return f"SQLSTATE {error.sqlstate}"
    return type(error).__name__


def check_role(role: str, *, reconcile: bool = False) -> None:
    env_key = ROLE_URLS[role]
    url = os.getenv(env_key, "").strip()
    if not url:
        raise ProbeError(f"{env_key} is missing or empty.")
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://"):
        if url.startswith(prefix):
            url = "postgresql://" + url[len(prefix):]
            break
    try:
        host = psycopg.conninfo.conninfo_to_dict(url).get("host")
    except psycopg.Error:
        raise ProbeError(f"{env_key} is not a valid PostgreSQL connection string.") from None
    if not isinstance(host, str) or "-pooler." not in host:
        raise ProbeError(f"{env_key} must use a pooled Neon endpoint.")
    try:
        with psycopg.connect(url, connect_timeout=10) as connection:
            if connection.execute("SELECT current_user, 1").fetchone() != (role, 1):
                raise ProbeError(f"{env_key} did not connect as {role}.")
            if reconcile:
                pending = connection.execute(
                    """
                    SELECT id, symbol
                    FROM (VALUES (1, 'BTCUSDT', 'pending')) AS orders(id, symbol, status)
                    WHERE status = 'pending'
                    """
                ).fetchall()
                if pending != [(1, "BTCUSDT")]:
                    raise ProbeError("Unexpected pending-order fixture result.")
    except psycopg.Error as error:
        raise ProbeError(f"{env_key} database check failed ({database_failure(error)}).") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("idle", "pending"))
    duration = parser.add_mutually_exclusive_group()
    duration.add_argument("--hours", type=int, choices=(1, 24))
    duration.add_argument("--minutes", type=int, choices=(10,))
    args = parser.parse_args()
    duration_minutes = args.minutes or (args.hours or 24) * 60
    deadline = time.monotonic() + duration_minutes * 60
    print(f"{args.mode} window start UTC: {datetime.now(UTC).isoformat()}", flush=True)
    reconcile_count = 0

    try:
        if args.mode == "pending":
            check_role("app_user_ops")
            while time.monotonic() < deadline:
                check_role("app_server_ops", reconcile=True)
                reconcile_count += 1
                time.sleep(max(0, min(RECONCILE_SECONDS, deadline - time.monotonic())))
        else:
            time.sleep(max(0, deadline - time.monotonic()))
    except ProbeError as error:
        print(f"Probe failed: {error}")
        return 1

    print(
        f"{args.mode} window end UTC: {datetime.now(UTC).isoformat()}\n"
        f"{args.mode}: {duration_minutes} min, "
        f"{reconcile_count} reconciles, 0 application rows written"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
