#!/usr/bin/env bash
# Runs on the instance (the deploy workflow sends it over ssh) and brings the stack up from
# ~/agropilot, where the workflow has just put compose.yaml and .env. Nothing else is needed there.
#
# Must work on a clean Ubuntu instance and on one that was already deployed many times.
set -euo pipefail

compose() { sudo docker compose "$@"; }
step() { echo; echo "==> $*"; }

# A function, so bash has read the whole script from ssh's stdin before anything runs.
main() {
  cd "$HOME/agropilot"

  step "Docker"
  df -h / | tail -1 | awk '{print "Disk: " $4 " free of " $2}'
  missing=()
  command -v docker >/dev/null || missing+=(docker.io)
  sudo docker compose version >/dev/null 2>&1 || missing+=(docker-compose-v2)
  if ((${#missing[@]})); then
    sudo apt-get update -qq
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${missing[@]}" >/dev/null
  fi
  sudo systemctl enable --now docker >/dev/null 2>&1
  compose version

  step "Images"
  # Before anything is stopped: a missing image fails the deploy while the old version keeps running.
  compose pull --quiet

  remove_systemd_setup

  step "PostgreSQL"
  compose up -d --wait --wait-timeout 120 postgres || failed
  # POSTGRES_PASSWORD only applies when the volume is first created; set it on every run so the Actions
  # secret stays the source of truth.
  compose exec -T postgres sh -c 'psql -q -U postgres -v ON_ERROR_STOP=1 -v password="$POSTGRES_PASSWORD"' \
    <<<"ALTER USER postgres PASSWORD :'password';"

  step "All services"
  # --wait: fails unless every healthcheck passes. The timeout also catches a container that keeps restarting.
  compose up -d --remove-orphans --wait --wait-timeout 180 || failed
  compose ps --format 'table {{.Service}}\t{{.Image}}\t{{.Status}}'

  # Photos need the instance role. Containers are one network hop further away than the host was.
  compose exec -T registry-service python -c \
    'import boto3, sys; sys.exit(boto3.Session().get_credentials() is None)' </dev/null ||
    echo "::warning::registry-service finds no AWS credentials, so plot photos will not work. If the instance has a role, set its metadata hop limit to 2."

  # Each deploy brings new images; without this the disk fills up. Older ones can be pulled again.
  sudo docker image prune -af >/dev/null
}

failed() {
  echo "The stack did not become healthy" >&2
  compose ps -a >&2
  compose logs --tail 40 >&2
  exit 1
}

# The setup before Compose: four systemd units and a hand-started PostgreSQL container. Its data is in the
# volume compose.yaml uses, so only the container goes. Does nothing once they are gone.
remove_systemd_setup() {
  local unit
  for unit in frontend planner weather registry; do
    if [ -e "/etc/systemd/system/$unit.service" ]; then
      echo "Removing the old $unit.service"
      sudo systemctl disable --now "$unit.service"
      sudo rm "/etc/systemd/system/$unit.service"
    fi
  done
  sudo systemctl daemon-reload
  local project
  if project=$(sudo docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' agropilot-postgres 2>/dev/null) &&
    [ -z "$project" ]; then
    echo "Removing the old PostgreSQL container (its data volume stays)"
    sudo docker stop -t 60 agropilot-postgres >/dev/null
    sudo docker rm agropilot-postgres >/dev/null
  fi
}

main "$@"
