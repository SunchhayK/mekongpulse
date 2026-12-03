#!/usr/bin/env bash
# Pre-queue pending Watch Runs for an officer exercise rehearsal.
#
# Signs in with OFFICER_PASSCODE, then creates N pending runs for one commune.
# Approve them from the officer console with target "exercise" so they post
# only to TELEGRAM_DEMO_CHANNEL_ID as CAP status="Exercise".
#
# Usage:
#   OFFICER_PASSCODE=... BASE_URL=https://api.example.run.app \
#     projects/scripts/prequeue_exercise_runs.sh [N] [COMMUNE_CODE]
set -euo pipefail

count="${1:-10}"
commune="${2:-080404}"
base_url="${BASE_URL:-http://localhost:8080}"
base_url="${base_url%/}"

if [[ -z "${OFFICER_PASSCODE:-}" ]]; then
  echo "✖ OFFICER_PASSCODE is not set" >&2
  exit 1
fi
if ! [[ "$count" =~ ^[0-9]+$ ]] || (( count < 1 )); then
  echo "✖ N must be a positive integer (got '$count')" >&2
  exit 1
fi

# JSON-encode the passcode in Python so quotes/backslashes cannot break the body.
login_body="$(python3 -c 'import json, os; print(json.dumps({"passcode": os.environ["OFFICER_PASSCODE"]}))')"
session="$(
  curl -fsS -X POST "$base_url/api/v1/officer/login" \
    -H "Content-Type: application/json" \
    --data-binary @- <<<"$login_body" |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["session"])'
)"
echo "✓ signed in to $base_url"

run_body="$(python3 -c 'import json, sys; print(json.dumps({"commune_code": sys.argv[1]}))' "$commune")"
for ((i = 1; i <= count; i++)); do
  run_id="$(
    curl -fsS -X POST "$base_url/api/v1/watch/runs" \
      -H "Content-Type: application/json" \
      -H "Authorization: Bearer $session" \
      --data-binary @- <<<"$run_body" |
      python3 -c 'import json, sys; r = json.load(sys.stdin)["run"]; print(r["id"], r["current_tier"], r["status"])'
  )"
  echo "✚ [$i/$count] $commune → $run_id"
done

echo
echo "Approve each with POST /api/v1/watch/runs/{run_id}/approve and body {\"target\": \"exercise\"}."
