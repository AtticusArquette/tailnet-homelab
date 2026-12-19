#!/usr/bin/env bash
# Rolling deploy of the API: start new replicas, wait until healthy, then remove the old ones.
set -euo pipefail
cd "$(dirname "$0")"

REPLICAS=2

echo "==> Building new API image"
if [ "${1:-}" = "--pull" ]; then docker compose pull api; else docker compose build api; fi

old=$(docker compose ps -q api)
echo "==> Old containers: $(echo "$old" | wc -w)"

echo "==> Starting $REPLICAS new replicas alongside the old ones"
docker compose up -d --no-deps --no-recreate --scale api=$((REPLICAS * 2)) api

new_ids=()
while IFS= read -r id; do
  [ -n "$id" ] && new_ids+=("$id")
done < <(comm -13 <(echo "$old" | sort) <(docker compose ps -q api | sort))

echo "==> Waiting for new replicas to become healthy"
for attempt in $(seq 1 30); do
  healthy=0
  for id in "${new_ids[@]}"; do
    status=$(docker inspect -f '{{.State.Health.Status}}' "$id")
    [ "$status" = "healthy" ] && healthy=$((healthy + 1))
  done
  echo "    $healthy/$REPLICAS healthy (attempt $attempt)"
  [ "$healthy" -eq "$REPLICAS" ] && break
  [ "$attempt" -eq 30 ] && { echo "!! New replicas never became healthy. Removing them, old version keeps running."; ((${#new_ids[@]})) && docker rm -f "${new_ids[@]}"; exit 1; }
  sleep 2
done

echo "==> Removing old replicas"
old_ids=()
while IFS= read -r id; do
  [ -n "$id" ] && old_ids+=("$id")
done <<< "$old"
if ((${#old_ids[@]})); then docker rm -f "${old_ids[@]}"; fi

echo "==> Done. Running:"
docker compose ps api
