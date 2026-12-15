#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${BACKUP_SOURCE_HOST:?Set the direct staging endpoint hostname}"
: "${BACKUP_ENCRYPTION_KEY:?Load the private backup passphrase}"
[[ "${#BACKUP_ENCRYPTION_KEY}" -ge 32 ]]

temporary_dir=$(mktemp -d)
trap 'rm -f -- "$temporary_dir/staging.dump.gpg" "$temporary_dir/objects.json" "$temporary_dir/prune.txt" "$temporary_dir/aws-config"; rmdir -- "$temporary_dir"' EXIT
source scripts/staging_storage.sh
configure_backup_storage "$temporary_dir"
storage s3api head-bucket --bucket "$BACKUP_S3_BUCKET" >/dev/null
stamp=$(date -u +%F)
weekday=$(date -u +%u)
prefix="riskfree-desk-staging/"

# Validate the source before passing the connection to the temporary PostgreSQL client.
(cd apps/api && uv run --locked python -m app.privacy_ops check-source)
snapshot_started_at=$(date -u +%FT%TZ)
export PGDATABASE="${DATABASE_URL_DIRECT/postgresql+psycopg:/postgresql:}"
docker run --rm -e PGDATABASE -e PGSSLMODE=require postgres:18 bash -c \
  'exec pg_dump --dbname "$PGDATABASE" --format=custom --no-owner' | gpg --batch --yes --pinentry-mode loopback \
  --passphrase-fd 3 --symmetric --cipher-algo AES256 --output "$temporary_dir/staging.dump.gpg" \
  3<<<"$BACKUP_ENCRYPTION_KEY"
unset PGDATABASE

storage s3api list-objects-v2 --bucket "$BACKUP_S3_BUCKET" > "$temporary_dir/objects.json"
python - "$temporary_dir/objects.json" "$temporary_dir/staging.dump.gpg" "$weekday" "$storage_budget" <<'PY'
import json
import os
import sys

inventory, encrypted, weekday, budget = sys.argv[1:]
with open(inventory) as source:
    retained = sum(item["Size"] for item in json.load(source).get("Contents", []))
projected = retained + os.path.getsize(encrypted) * (2 if weekday == "7" else 1)
limit = int(budget)
print(f"Backup bucket bytes: retained={retained}, projected={projected}, limit={limit}.")
if projected >= limit:
    print("::error title=Backup storage budget::Projected upload reaches the configured free-storage limit.")
    raise SystemExit(1)
PY
storage s3api put-object --bucket "$BACKUP_S3_BUCKET" --key "${prefix}daily/$stamp.dump.gpg" \
  --body "$temporary_dir/staging.dump.gpg" --metadata "snapshot-started-at=$snapshot_started_at" >/dev/null
stored_snapshot=$(storage s3api head-object --bucket "$BACKUP_S3_BUCKET" --key "${prefix}daily/$stamp.dump.gpg" \
  --query 'Metadata."snapshot-started-at"' --output text)
[[ "$stored_snapshot" == "$snapshot_started_at" ]]
if [[ "$weekday" == 7 ]]; then
  storage s3api put-object --bucket "$BACKUP_S3_BUCKET" --key "${prefix}weekly/$stamp.dump.gpg" \
    --body "$temporary_dir/staging.dump.gpg" --metadata "snapshot-started-at=$snapshot_started_at" >/dev/null
fi

storage s3api list-objects-v2 --bucket "$BACKUP_S3_BUCKET" --prefix "$prefix" > "$temporary_dir/objects.json"
python - "$temporary_dir/objects.json" "$prefix" > "$temporary_dir/prune.txt" <<'PY'
import json
import re
import sys
from datetime import UTC, date, datetime

inventory, prefix = sys.argv[1:]
pattern = re.compile(re.escape(prefix) + r"(daily|weekly)/(\d{4}-\d{2}-\d{2})\.dump\.gpg\Z")
groups = {"daily": [], "weekly": []}
with open(inventory) as source:
    objects = json.load(source).get("Contents", [])
for item in objects:
    match = pattern.fullmatch(item["Key"])
    if match:
        collection, stamp = match.groups()
        groups[collection].append((date.fromisoformat(stamp), item["Key"]))
today = datetime.now(UTC).date()
for name, limit, max_age in (("daily", 7, 7), ("weekly", 4, 28)):
    for index, (stamp, key) in enumerate(sorted(groups[name], reverse=True)):
        if index >= limit or (today - stamp).days >= max_age:
            print(key)
PY
while IFS= read -r key; do
  storage s3api delete-object --bucket "$BACKUP_S3_BUCKET" --key "$key" > /dev/null
done < "$temporary_dir/prune.txt"
echo "Encrypted staging backup uploaded and retention applied"
echo "Verified backup object: ${prefix}daily/$stamp.dump.gpg"
