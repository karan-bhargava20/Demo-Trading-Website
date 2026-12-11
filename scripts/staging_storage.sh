#!/usr/bin/env bash

configure_backup_storage() {
  local config_dir=$1
  if [[ -n "${BACKUP_S3_ENDPOINT:-}" ]]; then
    [[ "$BACKUP_S3_ENDPOINT" =~ ^https://br-[a-z0-9-]+\.storage\.c-[0-9]+\.([a-z0-9-]+)\.aws\.neon\.tech$ ]] || {
      echo 'Expected the direct Neon Object Storage endpoint.' >&2
      return 1
    }
    export AWS_DEFAULT_REGION="${BASH_REMATCH[1]}"
    export AWS_ACCESS_KEY_ID="${BACKUP_S3_ACCESS_KEY_ID:-${AWS_ACCESS_KEY_ID:-}}"
    export AWS_SECRET_ACCESS_KEY="${BACKUP_S3_SECRET_ACCESS_KEY:-${AWS_SECRET_ACCESS_KEY:-}}"
    storage_budget=4500000000
  else
    BACKUP_S3_ENDPOINT=${BACKUP_R2_ENDPOINT:?Set the private backup storage endpoint}
    BACKUP_S3_BUCKET=${BACKUP_R2_BUCKET:?Set the private backup bucket}
    [[ "$BACKUP_S3_ENDPOINT" =~ ^https://[a-f0-9]+\.r2\.cloudflarestorage\.com$ ]] || return 1
    export AWS_DEFAULT_REGION=auto
    export AWS_ACCESS_KEY_ID="${BACKUP_R2_ACCESS_KEY_ID:-${AWS_ACCESS_KEY_ID:-}}"
    export AWS_SECRET_ACCESS_KEY="${BACKUP_R2_SECRET_ACCESS_KEY:-${AWS_SECRET_ACCESS_KEY:-}}"
    storage_budget=9000000000
  fi
  [[ "${BACKUP_S3_BUCKET:-}" =~ ^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$ ]] || {
    echo 'Expected the dedicated private backup bucket name.' >&2
    return 1
  }
  : "${AWS_ACCESS_KEY_ID:?Load the scope-limited backup storage key}"
  : "${AWS_SECRET_ACCESS_KEY:?Load the scope-limited backup storage secret}"
  export AWS_CONFIG_FILE="$config_dir/aws-config"
  printf '[default]\ns3 =\n    addressing_style = path\n' > "$AWS_CONFIG_FILE"
}

storage() {
  aws --endpoint-url "$BACKUP_S3_ENDPOINT" "$@"
}
