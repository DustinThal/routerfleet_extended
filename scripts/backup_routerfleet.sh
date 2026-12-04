#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="${1:-docker-compose.yml}"
BACKUP_DIR="${2:-$REPO_ROOT/backups}"
KEEP_DAYS="${KEEP_DAYS:-30}"

cd "$REPO_ROOT"
set -a
# shellcheck disable=SC1091
source .env
set +a

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y%m%d-%H%M%S)"

echo "Dumping PostgreSQL to $BACKUP_DIR/routerfleet-db-$STAMP.sql"
docker compose -f "$COMPOSE_FILE" exec -T routerfleet-postgres \
    pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" > "$BACKUP_DIR/routerfleet-db-$STAMP.sql"

echo "Archiving /app_secrets to $BACKUP_DIR/routerfleet-secrets-$STAMP.tar.gz"
docker compose -f "$COMPOSE_FILE" exec -T routerfleet \
    tar czf - -C /app_secrets . > "$BACKUP_DIR/routerfleet-secrets-$STAMP.tar.gz"

find "$BACKUP_DIR" -maxdepth 1 -type f -mtime "+$KEEP_DAYS" -delete
echo "Backup complete. Keep the .sql and the secrets archive together."
