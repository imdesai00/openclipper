#!/usr/bin/env bash
# Restore a backup made by scripts/backup.sh into the running stack. THIS REPLACES the current database and stored media.
#
#   scripts/restore.sh BACKUP_FOLDER --yes                  (or: make restore BACKUP=... YES=1)
#
# The stack's containers must exist (docker compose up -d once, on a fresh machine). The application services are stopped
# while the data is replaced, then started again; database migrations run on start, so a backup from an older version works.
set -euo pipefail
cd "$(dirname "$0")/.."

src=""; yes=0
for a in "$@"; do
  case "$a" in
    --yes) yes=1 ;;
    -h|--help) sed -n 2,8p "$0"; exit 0 ;;
    *) src="$a" ;;
  esac
done
[ -n "$src" ] && [ -d "$src" ] || { echo "Give the backup folder (it contains db.dump)." >&2; exit 2; }
src=$(cd "$src" && pwd)
[ "$yes" = 1 ] || { echo "This REPLACES the database and stored media with the backup in $src." >&2; echo "Run again with --yes if that is what you want." >&2; exit 2; }

echo "Checking the backup..."
(cd "$src" && sha256sum -c SHA256SUMS >/dev/null) || { echo "The backup is damaged: a checksum does not match. Nothing was changed." >&2; exit 1; }
has_media=0; [ -f "$src/storage.tar" ] && has_media=1

dc() { docker compose --profile '*' "$@"; }
others=$(dc config --services | grep -vxE 'postgres|redis|ollama' | tr '\n' ' ')

echo "Starting the database and queue..."
docker compose up -d --wait postgres redis
echo "Stopping the application..."
# shellcheck disable=SC2086
dc stop $others >/dev/null 2>&1 || true

echo "Replacing the database..."
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS \"$POSTGRES_DB\" WITH (FORCE)" -c "CREATE DATABASE \"$POSTGRES_DB\""'
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --exit-on-error' < "$src/db.dump"

if [ "$has_media" = 1 ]; then
  echo "Replacing stored media..."
  # As the app user, from stdin: the extracted files are then owned by the app user with no chown, so no root is needed.
  docker compose run --rm --no-deps -T --entrypoint sh api -c 'rm -rf /data/storage && tar -C /data -xf -' < "$src/storage.tar"
else
  echo "This backup has no media (made with --no-media): the database is restored; files are not."
fi

echo "Clearing the job queue (its jobs belong to the old database)..."
docker compose exec -T redis valkey-cli FLUSHALL >/dev/null

echo "Starting the application..."
docker compose up -d --wait
echo "Restored from $src"
