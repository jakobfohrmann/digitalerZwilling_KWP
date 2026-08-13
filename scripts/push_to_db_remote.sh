#!/usr/bin/env bash
# Pusht lokal berechnete GPKGs (2_COMPUTE/computing_outputs/) auf den Server und
# importiert sie dort in die PostGIS-Datenbank.
#
# Kein SSH-Port-Forwarding (auf dem Server per sshd-Hardening deaktiviert):
# stattdessen werden die GPKGs per scp in ein Import-Verzeichnis auf dem Server
# kopiert und push_to_db.py in einem Einweg-Container laeuft, der im selben
# Docker-Netzwerk wie der db-Service haengt (DATABASE_URL zeigt auf den internen
# Hostnamen "db", kommt bereits aus der environment: der web-Service-Definition).
#
# Voraussetzung: STACK_DIR auf dem Server enthaelt die Compose-Datei des
# laufenden Stacks (Service-Namen "db" und "web").
#
# Verwendung:
#   scripts/push_to_db_remote.sh user@server [--force]
#   DEPLOY_SSH_TARGET=user@server scripts/push_to_db_remote.sh [--force]
#
# Optionale Env-Variablen (mit Defaults):
#   DEPLOY_STACK_DIR=/srv/jaki/stacks/eneka   Verzeichnis der Compose-Datei auf dem Server
#   DEPLOY_IMPORT_DIR=<STACK_DIR>/import       Ablage der GPKGs auf dem Server
#   DEPLOY_DOCKER_CONTEXT=rootless             docker --context fuer den Server

set -euo pipefail

usage() {
    grep '^#' "$0" | sed '1d;s/^# \{0,1\}//'
}

if [[ -n "${DEPLOY_SSH_TARGET:-}" ]]; then
    SSH_TARGET="$DEPLOY_SSH_TARGET"
else
    if [[ $# -eq 0 || "$1" == --* ]]; then
        usage
        exit 1
    fi
    SSH_TARGET="$1"
    shift
fi

STACK_DIR="${DEPLOY_STACK_DIR:-/srv/jaki/stacks/eneka}"
IMPORT_DIR="${DEPLOY_IMPORT_DIR:-${STACK_DIR}/import}"
DOCKER_CONTEXT="${DEPLOY_DOCKER_CONTEXT:-rootless}"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCAL_OUTPUTS_DIR="${ROOT_DIR}/2_COMPUTE/computing_outputs"

if ! compgen -G "${LOCAL_OUTPUTS_DIR}/*.gpkg" >/dev/null; then
    echo "Keine GPKG in ${LOCAL_OUTPUTS_DIR} gefunden -- erst 2_COMPUTE/compute_main.py laufen lassen." >&2
    exit 1
fi

echo "Lege Import-Verzeichnis auf dem Server an (${STACK_DIR#*/} -> import/) ..."
ssh "$SSH_TARGET" "mkdir -p '${IMPORT_DIR}'"

echo "Leere Import-Verzeichnis auf dem Server (alte Stände entfernen) ..."
ssh "$SSH_TARGET" "rm -f '${IMPORT_DIR}'/*.gpkg"

echo "Kopiere GPKGs nach ${SSH_TARGET}:${IMPORT_DIR}/ ..."
scp "${LOCAL_OUTPUTS_DIR}"/*.gpkg "${SSH_TARGET}:${IMPORT_DIR}/"

echo "Importiere in Postgres (Einweg-Container im internen Netzwerk) ..."
ssh "$SSH_TARGET" "cd '${STACK_DIR}' && docker --context ${DOCKER_CONTEXT} compose run --rm \
    -v '${IMPORT_DIR}:/app/2_COMPUTE/computing_outputs:ro' \
    -w /app \
    --entrypoint python \
    web push_to_db.py $*"
