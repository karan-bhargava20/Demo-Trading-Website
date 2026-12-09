#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${BACKUP_SOURCE_HOST:?Set the direct staging endpoint hostname}"
: "${BACKUP_R2_BUCKET:?Set the existing private R2 backup bucket}"
: "${BACKUP_R2_ENDPOINT:?Set the R2 S3 endpoint}"
[[ "$BACKUP_R2_ENDPOINT" =~ ^https://[a-f0-9]+\.r2\.cloudflarestorage\.com$ ]]
[[ "$BACKUP_R2_BUCKET" =~ ^[a-z0-9][a-z0-9-]+$ ]]
[[ "${#BACKUP_ENCRYPTION_KEY}" -ge 32 ]]

temporary_dir=$(mktemp -d)
trap 'rm -f -- "$temporary_dir/staging.dump.gpg" "$temporary_dir/objects.json" "$temporary_dir/prune.txt"; rmdir -- "$temporary_dir"' EXIT
stamp=$(date -u +%F)
weekday=$(date -u +%u)
bucket="s3://$BACKUP_R2_BUCKET"
prefix="riskfree-desk-staging/"

# Validate the source before passing the connection to the temporary PostgreSQL client.
(cd apps/api && uv run --locked python -m app.privacy_ops check-source)
export PGDATABASE="${DATABASE_URL_DIRECT/postgresql+psycopg:/postgresql:}"
docker run --rm -e PGDATABASE -e PGSSLMODE=require postgres:18 bash -c \
  'exec pg_dump --dbname "$PGDATABASE" --format=custom --no-owner' | gpg --batch --yes --pinentry-mode loopback \
  --passphrase-fd 3 --symmetric --cipher-algo AES256 --output "$temporary_dir/staging.dump.gpg" \
  3<<<"$BACKUP_ENCRYPTION_KEY"
unset PGDATABASE

r2() { aws --endpoint-url "$BACKUP_R2_ENDPOINT" "$@"; }
r2 s3api list-objects-v2 --bucket "$BACKUP_R2_BUCKET" > "$temporary_dir/objects.json"
python - "$temporary_dir/objects.json" "$temporary_dir/staging.dump.gpg" "$weekday" <<'PY'
import json
import os
import sys

inventory, encrypted, weekday = sys.argv[1:]
with open(inventory) as source:
    retained = sum(item["Size"] for item in json.load(source).get("Contents", []))
projected = retained + os.path.getsize(encrypted) * (2 if weekday == "7" else 1)
if projected >= 9_000_000_000:
    raise SystemExit("Backup bucket is approaching the configured free-storage budget.")
PY
r2 s3 cp "$temporary_dir/staging.dump.gpg" "$bucket/${prefix}daily/$stamp.dump.gpg" --only-show-errors
if [[ "$weekday" == 7 ]]; then
  r2 s3 cp "$temporary_dir/staging.dump.gpg" "$bucket/${prefix}weekly/$stamp.dump.gpg" --only-show-errors
fi

r2 s3api list-objects-v2 --bucket "$BACKUP_R2_BUCKET" --prefix "$prefix" > "$temporary_dir/objects.json"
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
  r2 s3api delete-object --bucket "$BACKUP_R2_BUCKET" --key "$key" > /dev/null
done < "$temporary_dir/prune.txt"
echo "Encrypted staging backup uploaded and retention applied"
