#!/usr/bin/env bash
set -euo pipefail
umask 077

key=${BACKUP_RESTORE_OBJECT:?Set the exact backup object key}
[[ "$key" =~ ^riskfree-desk-staging/(daily|weekly)/[0-9]{4}-[0-9]{2}-[0-9]{2}\.dump\.gpg$ ]]
: "${BACKUP_ENCRYPTION_KEY:?Load the private backup passphrase}"
if [[ -n "${BACKUP_REPLACE_RESTORE_HOST:-}" ]]; then
  [[ "$BACKUP_REPLACE_RESTORE_HOST" == "${BACKUP_RESTORE_HOST:-}" ]]
fi

work=$(mktemp -d)
trap 'rm -f -- "$work/archive.dump.gpg" "$work/archive.dump" "$work/aws-config"; rmdir -- "$work"' EXIT
source scripts/staging_storage.sh
configure_backup_storage "$work"
export BACKUP_RESTORE_STARTED_AT
BACKUP_RESTORE_STARTED_AT=$(date -u +%FT%TZ)
export BACKUP_RESTORE_ARCHIVE="$work/archive.dump.gpg"
export BACKUP_RESTORE_SNAPSHOT_AT
BACKUP_RESTORE_SNAPSHOT_AT=$(storage s3api get-object --bucket "$BACKUP_S3_BUCKET" --key "$key" \
  --query 'Metadata."snapshot-started-at"' --output text "$BACKUP_RESTORE_ARCHIVE")
[[ "$BACKUP_RESTORE_SNAPSHOT_AT" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]]
echo 'Downloaded the requested encrypted staging backup.'

status=$(curl --silent --show-error --head --max-time 15 --output /dev/null --write-out '%{http_code}' \
  "$BACKUP_S3_ENDPOINT/$BACKUP_S3_BUCKET/$key")
case "$status" in
  401|403|404) echo "Anonymous object access denied (HTTP $status).";;
  *) echo "Unexpected anonymous object status (HTTP $status)." >&2; exit 1;;
esac

if [[ -z "${BACKUP_RESTORE_HOST:-}" ]]; then
  printf '%s\n' "$BACKUP_ENCRYPTION_KEY" | gpg --batch --pinentry-mode loopback --passphrase-fd 0 \
    --decrypt --output "$work/archive.dump" "$BACKUP_RESTORE_ARCHIVE"
  docker run --rm -i postgres:18 pg_restore --list < "$work/archive.dump" >/dev/null
  echo 'The stored backup decrypted successfully and contains a readable PostgreSQL archive.'
  exit 0
fi

(cd apps/api && PYTHONPATH=. uv run --locked python ../../scripts/neon_restore_drill.py)
