#!/usr/bin/env bash
# Back up OpenClipper: the database (pg_dump) and the stored media, into one folder you can copy anywhere.
#
#   scripts/backup.sh [--no-media] [--force] [FOLDER]      (or: make backup)
#
# FOLDER defaults to ./backups. A backup is a new sub-folder "openclipper-<UTC time>" holding db.dump, storage.tar,
# manifest.json and SHA256SUMS. Needs a running stack (docker compose up).
#
# NOT in the backup, on purpose: your .env. It holds the keys that decrypt stored provider API keys and the webhook address.
# Keep a copy of .env somewhere safe, separately. A restore without the same APP_ENCRYPTION_KEY still works, but the saved
# AI provider keys and the webhook cannot be read and must be entered again.
set -euo pipefail
cd "$(dirname "$0")/.."

media=1; force=0; dest="backups"
for a in "$@"; do
  case "$a" in
    --no-media) media=0 ;;
    --force) force=1 ;;
    -h|--help) sed -n 2,14p "$0"; exit 0 ;;
    *) dest="$a" ;;
  esac
done

dc() { docker compose "$@"; }
psql_q() { dc exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "$1"' _ "$1"; }

dc ps --status running --services 2>/dev/null | grep -qx postgres || { echo "The stack is not running. Start it with: docker compose up -d" >&2; exit 1; }

busy=$(psql_q "select count(*) from processing_jobs where status in ('queued','running')")
if [ "$busy" != "0" ] && [ "$force" != "1" ]; then
  echo "$busy job(s) are queued or running. A backup taken now could hold a half-written file." >&2
  echo "Wait for them to finish, or run with --force to back up anyway." >&2
  exit 1
fi

stamp=$(date -u +%Y%m%dT%H%M%SZ)
out="$dest/openclipper-$stamp"
mkdir -p "$out"; out=$(cd "$out" && pwd)
umask 077

echo "Backing up the database..."
dc exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$out/db.dump"

if [ "$media" = "1" ]; then
  echo "Backing up stored media..."
  # Read as the app user (the files' owner; they are private to it) and stream the archive out, so nothing here needs root,
  # extra capabilities or write access to this folder from inside the container.
  dc run --rm --no-deps -T --entrypoint tar api -C /data -cf - storage > "$out/storage.tar"
fi

head_rev=$(psql_q "select version_num from alembic_version")
manifest="$out/manifest.json"
{
  printf '{\n'
  printf '  "format": 1,\n'
  printf '  "created_at": "%s",\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  printf '  "schema_revision": "%s",\n' "$head_rev"
  printf '  "includes_media": %s,\n' "$([ "$media" = 1 ] && echo true || echo false)"
  printf '  "taken_with_jobs_running": %s,\n' "$([ "$busy" != 0 ] && echo true || echo false)"
  printf '  "counts": {"users": %s, "projects": %s, "sources": %s, "clips": %s, "media_assets": %s}\n' \
    "$(psql_q 'select count(*) from users')" "$(psql_q 'select count(*) from projects')" "$(psql_q 'select count(*) from video_sources')" \
    "$(psql_q 'select count(*) from clips')" "$(psql_q 'select count(*) from media_assets')"
  printf '}\n'
} > "$manifest"
(cd "$out" && sha256sum db.dump manifest.json $([ "$media" = 1 ] && echo storage.tar) > SHA256SUMS)

echo "Done: $out"
du -sh "$out"/* | sed 's/^/  /'
echo "Remember: .env is not in the backup. Keep it safe, separately."
