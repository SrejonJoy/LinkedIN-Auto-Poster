#!/usr/bin/env bash
set -euo pipefail

project_dir="/mnt/e/linkedin"
docker_ready=false

for attempt in $(seq 1 30); do
    if docker info >/dev/null 2>&1; then
        docker_ready=true
        break
    fi
    sleep 2
done

if [ "$docker_ready" != true ]; then
    echo "Docker Engine did not become ready in WSL." >&2
    exit 1
fi

if ! docker inspect omniroute >/dev/null 2>&1; then
    echo "The required omniroute container does not exist." >&2
    exit 1
fi

if ! docker network inspect linkedin-automation >/dev/null 2>&1; then
    docker network create linkedin-automation >/dev/null
fi

omniroute_networks="$(docker inspect --format '{{json .NetworkSettings.Networks}}' omniroute)"
if ! printf '%s' "$omniroute_networks" | grep -q '"linkedin-automation"'; then
    docker network connect --alias omniroute linkedin-automation omniroute
fi

docker compose \
    -f "$project_dir/docker-compose.yml" \
    --env-file "$project_dir/.env" \
    --profile automation \
    up -d
