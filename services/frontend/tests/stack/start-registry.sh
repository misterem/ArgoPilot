#!/usr/bin/env bash
# registry-service for the end-to-end test: a fresh copy of the demo seed in a temp folder (never registry.db).
set -euo pipefail
cd "$(dirname "$0")/../../../registry-service"

dir=$(mktemp -d)
bash seed_registry.sh "$dir/registry.db"
# The seed plants North block (tomato, 145-day season) on 2026-03-01, so its season is over; replant it
# 60 days ago so the planner has a plan for today whatever the date.
planted=$(python3 -c 'import datetime; print(datetime.date.today() - datetime.timedelta(days=60))')
sqlite3 "$dir/registry.db" "UPDATE plots SET planting_date = '$planted' WHERE name = 'North block';"
export DATABASE_URL="sqlite:///$dir/registry.db"

# AWS unreachable: an endpoint nothing listens on and fake credentials, so no call can reach a real account
# (not even from a laptop with ~/.aws/credentials). The plan page never needs S3.
export AWS_REGION=us-east-1 AWS_S3_BUCKET=e2e-no-such-bucket AWS_ENDPOINT_URL=http://127.0.0.1:9
export AWS_ACCESS_KEY_ID=e2e AWS_SECRET_ACCESS_KEY=e2e
unset AWS_PROFILE AWS_SESSION_TOKEN

exec uv run --quiet uvicorn main:app --host 127.0.0.1 --port "${PORT:-18000}"
