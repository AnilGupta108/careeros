#!/usr/bin/env bash
# Build and (re)start CareerOS. The data volume is preserved across deploys.
set -euo pipefail
cd "$(dirname "$0")"
[ -f .env ] || { echo "Missing deploy/.env (copy env.example)"; exit 1; }
docker compose up -d --build
set -a; . ./.env; set +a
for i in $(seq 1 30); do
  if docker compose exec -T app python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8765/api/health',timeout=4)" 2>/dev/null; then
    echo "healthy: https://$DOMAIN"; exit 0
  fi
  sleep 2
done
echo "health check failed"; docker compose logs --tail 50 app; exit 1
