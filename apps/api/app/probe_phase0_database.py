"""Verify Phase 0 staging assertions without logging connection details."""

import os

import psycopg


def main() -> int:
    try:
        with psycopg.connect(
            os.environ["DATABASE_URL_DIRECT"], connect_timeout=10
        ) as connection:
            roles = connection.execute(
                """
                SELECT rolname, rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls,
                       has_schema_privilege(rolname, 'public', 'USAGE'),
                       has_schema_privilege(rolname, 'public', 'CREATE'),
                       has_table_privilege(rolname, 'public.feature_flags', 'SELECT'),
                       has_table_privilege(rolname, 'public.support_requests', 'INSERT')
                FROM pg_roles
                WHERE rolname IN ('app_user_ops', 'app_server_ops')
                ORDER BY rolname
                """
            ).fetchall()
            minors = connection.execute(
                "SELECT enabled, signoff_ref FROM public.feature_flags WHERE key = 'minors'"
            ).fetchone()
    except (KeyError, psycopg.Error):
        print("Phase 0 database verification could not query staging.")
        return 1

    expected = [
        ("app_server_ops", False, True, False, True, True),
        ("app_user_ops", False, True, False, False, False),
    ]
    if roles != expected or minors != (False, None):
        print("Phase 0 database role privileges or minors defaults differ from expectations.")
        return 1

    print("Staging runtime roles have expected schema and table privileges.")
    print("Staging minors flag is disabled with an empty sign-off reference.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
