"""Restore a fresh or stored staging archive to an isolated Neon database."""

import os
import re
import secrets
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.privacy_ops import apply_markers, grants_match, owner_url, snapshot_markers

RESTORE_DATABASE = "phase1d_restore_drill"
CLOUD_ADMIN_DEFAULT_ACL = re.compile(
    r"\d+;\s+\d+\s+\d+\s+DEFAULT ACL\s+public\s+DEFAULT PRIVILEGES FOR "
    r"(?:TABLES|SEQUENCES)\s+cloud_admin\s*"
)
PUBLIC_SCHEMA = re.compile(r"\d+;\s+\d+\s+\d+\s+SCHEMA\s+-\s+public\s+.*")


def postgres_command(*arguments: str, restore_directory: Path | None = None) -> list[str]:
    command = ["docker", "run", "--rm", "-i", "-e", "PGDATABASE"]
    if restore_directory is not None:
        command.extend(["--mount", f"type=bind,source={restore_directory},target=/restore,readonly"])
    return command + [
        "postgres:18",
        "sh", "-c", 'exec "$@" --dbname "$PGDATABASE"', "sh", *arguments,
    ]


def managed_defaults(connection: psycopg.Connection) -> list[tuple]:
    return connection.execute("""
        SELECT d.defaclobjtype::text, d.defaclacl::text
        FROM pg_default_acl d JOIN pg_namespace n ON n.oid=d.defaclnamespace
        WHERE n.nspname='public' AND pg_get_userbyid(d.defaclrole)='cloud_admin'
          AND d.defaclobjtype IN ('S','r')
        ORDER BY d.defaclobjtype
    """).fetchall()


def write_restore_list(archive: Path, contents: Path) -> int:
    with archive.open("rb") as dump_file:
        outcome = subprocess.run(
            ["docker", "run", "--rm", "-i", "postgres:18", "pg_restore", "--list"],
            stdin=dump_file, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
        )
    entries = outcome.stdout.decode("utf-8").splitlines(keepends=True)
    kept = [
        line for line in entries
        if not CLOUD_ADMIN_DEFAULT_ACL.fullmatch(line) and not PUBLIC_SCHEMA.fullmatch(line.rstrip())
    ]
    contents.write_text("".join(kept), encoding="utf-8")
    return len(entries) - len(kept)


def restore_error(stderr: bytes) -> str:
    diagnostics = stderr.decode("utf-8", errors="replace")
    categories = {
        "already exists": "duplicate object",
        "permission denied": "permission denied",
        "must be owner": "incorrect object ownership",
        "must be superuser": "requires elevated PostgreSQL permissions",
        "does not exist": "missing database object or role",
        "not available": "unavailable PostgreSQL extension or feature",
        "connection": "PostgreSQL connection failure",
        "input file": "archive input failure",
    }
    first_error = next(
        (line for line in diagnostics.splitlines() if line.startswith("pg_restore: error:")),
        "",
    ).lower()
    for snippet, label in categories.items():
        if snippet in first_error:
            return label
    return "unclassified pg_restore failure"


def encrypt_fresh_dump(source: str, archive: Path, gpg: list[str]) -> None:
    with subprocess.Popen(
        postgres_command("pg_dump", "--format=custom", "--no-owner"),
        env={**os.environ, "PGDATABASE": source}, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as dump:
        assert dump.stdout is not None
        try:
            subprocess.run(
                [*gpg, "--symmetric", "--cipher-algo", "AES256", "--output", str(archive)],
                stdin=dump.stdout, check=True, stderr=subprocess.DEVNULL,
            )
        finally:
            dump.stdout.close()
        if dump.wait() != 0:
            raise RuntimeError("The staging dump failed.")
    print("Encrypted staging archive created on the runner.", flush=True)


def main() -> None:
    source_host = os.environ["BACKUP_SOURCE_HOST"]
    target_host = os.environ["BACKUP_RESTORE_HOST"]
    if target_host == source_host or not re.fullmatch(r"ep-[a-z0-9-]+\.c-\d+\.[a-z0-9-]+\.aws\.neon\.tech", target_host):
        raise ValueError("The restore target must be a separate direct Neon endpoint.")
    stored_archive = os.environ.get("BACKUP_RESTORE_ARCHIVE")
    replace_host = os.environ.get("BACKUP_REPLACE_RESTORE_HOST")
    if replace_host and (replace_host != target_host or not stored_archive):
        raise ValueError("Replacing a drill copy requires the same confirmed hostname and a stored backup.")
    source = owner_url("DATABASE_URL_DIRECT", source_host)
    target_parameters = conninfo_to_dict(source)
    target_parameters.pop("hostaddr", None)
    target_parameters["host"] = target_host
    target_parameters["dbname"] = RESTORE_DATABASE
    target = make_conninfo(**target_parameters)

    with psycopg.connect(source) as original, psycopg.connect(target) as destination:
        target_state = destination.execute("""
            SELECT current_database(), current_user, pg_get_userbyid(datdba),
                   NOT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname='public')
            FROM pg_database WHERE datname=current_database()
            """).fetchone()
        if target_state is None or target_state[:3] != (RESTORE_DATABASE, "app_owner", "app_owner"):
            raise ValueError("The target must be the isolated drill database owned by app_owner.")
        if not target_state[3]:
            if not replace_host:
                raise ValueError("The drill database must be empty unless replacement was explicitly confirmed.")
            previous_revision = destination.execute("SELECT version_num FROM public.alembic_version").fetchone()
            current_revision = original.execute("SELECT version_num FROM public.alembic_version").fetchone()
            if previous_revision is None or previous_revision != current_revision or not grants_match(destination):
                raise ValueError("The populated target does not match the previously verified restore copy.")
        expected_defaults = managed_defaults(original)
        if expected_defaults != managed_defaults(destination):
            raise ValueError("The target must already have the staging Neon-managed default ACLs.")
    print("Verified the isolated drill database and its owner.", flush=True)
    replace_options = ("--clean", "--if-exists") if replace_host else ()
    if replace_options:
        print("Replacing the explicitly confirmed disposable restore copy in one transaction.", flush=True)

    incident = None
    if stored_archive:
        incident = datetime.fromisoformat(os.environ["BACKUP_RESTORE_STARTED_AT"])
        snapshot_at = datetime.fromisoformat(os.environ["BACKUP_RESTORE_SNAPSHOT_AT"])
        archive_age = (incident - snapshot_at).total_seconds()
        if incident.utcoffset() is None or archive_age < 0:
            raise ValueError("Invalid stored backup timestamps.")
    backup_started = monotonic()
    with TemporaryDirectory(prefix="riskfree-neon-drill-") as directory:
        work = Path(directory)
        passphrase = work / "passphrase"
        passphrase.touch(mode=0o600)
        phrase = os.environ["BACKUP_ENCRYPTION_KEY"] if stored_archive else secrets.token_hex(32)
        passphrase.write_text(phrase + "\n", encoding="utf-8")
        gpg = ["gpg", "--batch", "--yes", "--pinentry-mode", "loopback", "--passphrase-file", str(passphrase)]
        archive = Path(stored_archive) if stored_archive else work / "staging.dump.gpg"
        if not stored_archive:
            encrypt_fresh_dump(source, archive, gpg)
        recovery_started = monotonic()
        decrypted = work / "staging.dump"
        subprocess.run([*gpg, "--output", str(decrypted), "--decrypt", str(archive)],
                       check=True, stderr=subprocess.DEVNULL)
        managed_acl_count = write_restore_list(decrypted, work / "contents.list")
        print(f"Preserved {managed_acl_count} pre-existing Neon-managed schema or ACL entries.", flush=True)
        with decrypted.open("rb") as dump_file:
            restored = subprocess.run(
                postgres_command(
                    "pg_restore", "--no-owner", "--exit-on-error", "--single-transaction",
                    "--use-list=/restore/contents.list", *replace_options, restore_directory=work,
                ),
                env={**os.environ, "PGDATABASE": target}, stdin=dump_file, stderr=subprocess.PIPE, check=False,
            )
            if restored.returncode:
                raise SystemExit(f"Neon pg_restore failed: {restore_error(restored.stderr)}")

    with psycopg.connect(source) as original:
        authoritative = snapshot_markers(original)["markers"]
        source_revision = original.execute("SELECT version_num FROM public.alembic_version").fetchone()
    with psycopg.connect(target) as destination:
        if source_revision is None or destination.execute(
            "SELECT version_num FROM public.alembic_version"
        ).fetchone() != source_revision:
            raise RuntimeError("The restored migration head is unexpected.")
        if not grants_match(destination) or managed_defaults(destination) != expected_defaults:
            raise RuntimeError("The restored privacy grants are unexpected.")
        label = f"restore-drill:{secrets.token_hex(12)}"
        marker = destination.execute("""
            INSERT INTO public.users(google_sub,email) VALUES (%s,'restore-drill@example.invalid')
            RETURNING public.fn_deletion_marker(deletion_key)
            """, (label,)).fetchone()
        assert marker and isinstance(authoritative, list)
        removed = apply_markers(destination, [*authoritative, marker[0]])
        if removed < 1 or destination.execute("SELECT 1 FROM public.users WHERE google_sub=%s", (label,)).fetchone():
            raise RuntimeError("Deletion replay did not remove the restore drill fixture.")
    print(f"Neon restore and privacy grants passed. Replayed deletion markers for {removed} restored rows.")
    if incident is None:
        archive_age = recovery_started - backup_started
        recovery_seconds = monotonic() - recovery_started
    else:
        recovery_seconds = (datetime.now(UTC) - incident).total_seconds()
    print(f"Conservative backup age at the simulated incident: {archive_age:.2f}s.")
    print(f"Recovery through deletion and privilege verification: {recovery_seconds:.2f}s.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Restore drill subprocess failed: {error.cmd[0]}") from None
    except (psycopg.Error, OSError, KeyError) as error:
        raise SystemExit(f"Restore drill connection or input check failed: {type(error).__name__}") from None
