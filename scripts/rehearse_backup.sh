#!/usr/bin/env bash
set -euo pipefail
umask 077

temporary_dir=$(mktemp -d)
trap 'rm -f -- "$temporary_dir/archive.gpg" "$temporary_dir/archive.dump"; rmdir -- "$temporary_dir"' EXIT
fixture_url='postgresql://postgres:disposable-restore-fixture@127.0.0.1:5432'
export DATABASE_URL_DIRECT="$fixture_url/phase1d_drill_source"
export REHEARSAL_RESTORE_URL="$fixture_url/phase1d_drill_restore"
api() { (cd apps/api && uv run --locked "$@"); }

api python - <<'PY'
import os
import psycopg

with psycopg.connect(os.environ['DATABASE_URL_DIRECT'].rsplit('/', 1)[0] + '/postgres', autocommit=True) as db:
    db.execute('CREATE DATABASE phase1d_drill_source')
    db.execute('CREATE DATABASE phase1d_drill_restore')
    db.execute('CREATE ROLE app_server_ops')
    db.execute('CREATE ROLE app_user_ops')
PY
api alembic upgrade head
api python - <<'PY'
import os
import psycopg

with psycopg.connect(os.environ['DATABASE_URL_DIRECT']) as db:
    db.execute("""INSERT INTO public.users(google_sub,email)
        VALUES ('expired-fixture','expired@example.invalid'),('active-fixture','active@example.invalid')""")
PY

passphrase=$(openssl rand -hex 32)
export PGDATABASE="$DATABASE_URL_DIRECT"
started=$(date -u +%s)
docker run --rm --network host -e PGDATABASE postgres:18 bash -c \
  'exec pg_dump --dbname "$PGDATABASE" --format=custom --no-owner' | gpg --batch --yes --pinentry-mode loopback \
  --passphrase-fd 3 --symmetric --cipher-algo AES256 --output "$temporary_dir/archive.gpg" 3<<<"$passphrase"
backup_ready=$(date -u +%s)

api python - <<'PY'
import os
import psycopg

with psycopg.connect(os.environ['DATABASE_URL_DIRECT']) as db:
    db.execute("DELETE FROM public.users WHERE google_sub='expired-fixture'")
PY

recovery_started=$(date -u +%s)
printf '%s\n' "$passphrase" | gpg --batch --pinentry-mode loopback --passphrase-fd 0 \
  --decrypt --output "$temporary_dir/archive.dump" "$temporary_dir/archive.gpg"
unset passphrase
export PGDATABASE="$REHEARSAL_RESTORE_URL"
docker run --rm -i --network host -e PGDATABASE postgres:18 bash -c \
  'exec pg_restore --dbname "$PGDATABASE" --no-owner --clean --if-exists --exit-on-error --single-transaction' \
  < "$temporary_dir/archive.dump"
unset PGDATABASE

api python - <<'PY'
import os
import psycopg

from app.privacy_ops import apply_markers, grants_match, snapshot_markers

with psycopg.connect(os.environ['DATABASE_URL_DIRECT']) as source:
    marker_snapshot = snapshot_markers(source)
    expected_revision = source.execute('SELECT version_num FROM public.alembic_version').fetchone()
with psycopg.connect(os.environ['REHEARSAL_RESTORE_URL']) as restored:
    assert expected_revision and restored.execute('SELECT version_num FROM public.alembic_version').fetchone() == expected_revision
    assert grants_match(restored)
    assert restored.execute('SELECT count(*) FROM public.users').fetchone() == (2,)
    assert apply_markers(restored, marker_snapshot['markers']) == 1
    assert restored.execute('SELECT google_sub FROM public.users').fetchall() == [('active-fixture',)]
print('Restored privacy schema and grants. Deletion replay removed the deleted fixture and retained the active fixture.')
PY
printf 'Disposable backup duration: %ss. Backup age at simulated incident: %ss. Restore and verification: %ss.\n' \
  "$((backup_ready - started))" "$((recovery_started - backup_ready))" "$(($(date -u +%s) - recovery_started))"
