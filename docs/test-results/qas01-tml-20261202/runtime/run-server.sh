#!/bin/sh
set -eu
base=/home/tmluser2/escrow-qas01-tml-20261202
run=${1:-final}
port=${2:-18081}
export PYTHONPATH="$base/source"
export ESCROW_DB_PATH="$base/$run/data/qas01.sqlite3"
export CUSTOMER_DB_PATH="$base/$run/data/customer.sqlite3"
export QAS_OBSERVATIONS="$base/$run/data/holds.jsonl"
export QAS_FIXTURE="$base/$run/data/fixture.json"
ulimit -n 8192
cd "$base/source"
exec "$base/python-runtime" -m uvicorn tools.observe:app --host 127.0.0.1 --port "$port" --workers 1 --backlog 2048 --no-access-log
