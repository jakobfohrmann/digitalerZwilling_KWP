#!/bin/sh
set -e

python3 /app/sync_etl_input_scripts.py

exec "$@"
