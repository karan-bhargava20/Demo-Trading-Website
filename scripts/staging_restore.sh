#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${BACKUP_R2_BUCKET:?Set the private backup bucket}"
: "${BACKUP_R2_ENDPOINT:?Set the R2 S3 endpoint}"
: "${BACKUP_ENCRYPTION_KEY:?Load the private backup passphrase}"
key=${1:-}
[[ "$key" =~ ^riskfree-desk-staging/(daily|weekly)/[0-9]{4}-[0-9]{2}-[0-9]{2}\.dump\.gpg$ ]]
[[ "$BACKUP_R2_ENDPOINT" =~ ^https://[a-f0-9]+\.r2\.cloudflarestorage\.com$ ]]
[[ "$BACKUP_R2_BUCKET" =~ ^[a-z0-9][a-z0-9-]+$ ]]
temporary_dir=$(mktemp -d)
trap 'rm -f -- "$temporary_dir/staging.dump.gpg" "$temporary_dir/staging.dump" "$temporary_dir/deletions.json"; rmdir -- "$temporary_dir"' EXIT
ops() { (cd apps/api && uv run --locked python -m app.privacy_ops "$@"); }
ops check-restore
echo "Restore started at $(date -u +%FT%TZ)"
aws --endpoint-url "$BACKUP_R2_ENDPOINT" s3 cp "s3://$BACKUP_R2_BUCKET/$key" \
  "$temporary_dir/staging.dump.gpg" --only-show-errors

# Verify decryption before changing the disposable branch. Temporary files are owner-only.
printf '%s\n' "$BACKUP_ENCRYPTION_KEY" | gpg --batch --pinentry-mode loopback --passphrase-fd 0 \
  --output "$temporary_dir/staging.dump" --decrypt "$temporary_dir/staging.dump.gpg"
export PGDATABASE="${BACKUP_RESTORE_URL/postgresql+psycopg:/postgresql:}"
if ! docker run --rm -i -e PGDATABASE -e PGSSLMODE=require postgres:18 bash -c \
  'exec pg_restore --dbname "$PGDATABASE" --no-owner --clean --if-exists --exit-on-error --single-transaction' \
  < "$temporary_dir/staging.dump" 2>/dev/null; then
  echo 'Restore failed. Check the private restore branch and PostgreSQL roles.' >&2
  exit 1
fi
unset PGDATABASE

ops snapshot --file "$temporary_dir/deletions.json"
ops reapply --file "$temporary_dir/deletions.json"
echo "Backup restored and deletion replay complete at $(date -u +%FT%TZ)"
