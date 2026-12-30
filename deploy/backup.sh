#!/usr/bin/env bash
# Consistent SQLite snapshot, integrity-checked, 14 kept locally; optional upload to Cloudflare R2.
# Optional env: R2_BUCKET, R2_ENDPOINT, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY (needs awscli)
set -euo pipefail
cd "$(dirname "$0")"
OUT="$(pwd)/backups"; mkdir -p "$OUT"
TS=$(date -u +%Y%m%dT%H%M%SZ)
docker compose exec -T app python -c "
import sqlite3, glob, os
os.makedirs('/tmp/snap', exist_ok=True)
for p in glob.glob('/data/**/*.db', recursive=True):
    d = sqlite3.connect('/tmp/snap/' + os.path.basename(p))
    sqlite3.connect(p).backup(d); d.close(); print('snapshot', p)
"
CID=$(docker compose ps -q app)
mkdir -p "$OUT/$TS"
docker cp "$CID":/tmp/snap/. "$OUT/$TS/"
docker compose exec -T app rm -rf /tmp/snap
for f in "$OUT/$TS"/*.db; do
  [ "$(sqlite3 "$f" 'PRAGMA integrity_check;')" = "ok" ] || { echo "INTEGRITY FAIL $f"; exit 1; }
done
tar -C "$OUT" -czf "$OUT/careeros-$TS.tgz" "$TS" && rm -rf "$OUT/$TS"
echo "backup ok: $OUT/careeros-$TS.tgz"
ls -1t "$OUT"/careeros-*.tgz | tail -n +15 | xargs -r rm -f
if [ -n "${R2_BUCKET:-}" ] && command -v aws >/dev/null; then
  aws s3 cp "$OUT/careeros-$TS.tgz" "s3://$R2_BUCKET/" --endpoint-url "$R2_ENDPOINT" && echo "uploaded to R2"
fi
# Restore: docker compose stop app; copy the .db files back into the careeros-data volume; docker compose start app.
