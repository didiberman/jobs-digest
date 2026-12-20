#!/usr/bin/env bash
# Optional: serve the dashboard on your own domain through a Cloudflare Worker. Safe to re-run.
#
# Required environment:
#   CF_API_TOKEN     Cloudflare API token with: Account > Workers Scripts: Edit,
#                    Zone > Workers Routes: Edit, Zone > DNS: Edit (for the zone below)
#                    (or CF_API_TOKEN_FILE with the token in a file; never printed)
#   CF_ZONE          the domain in Cloudflare, e.g. example.com
#   SUBDOMAIN        e.g. jobs  ->  https://jobs.example.com
#   PROJECT_ID       Google Cloud project where the dashboard is deployed
# Optional: REGION (europe-west3), WORKER_NAME (jobs-digest-proxy), GITHUB_REPO (to store DASHBOARD_URL for email links)
#
# Needs: curl, jq, gcloud; gh if GITHUB_REPO is set. Run after the first successful deploy.
set -euo pipefail
for v in CF_ZONE SUBDOMAIN PROJECT_ID; do [ -n "${!v:-}" ] || { echo "Missing $v" >&2; exit 1; }; done
if [ -n "${CF_API_TOKEN:-}" ]; then TOKEN=$CF_API_TOKEN
elif [ -n "${CF_API_TOKEN_FILE:-}" ]; then TOKEN=$(tr -d '\r\n' < "$CF_API_TOKEN_FILE")
else echo "Missing CF_API_TOKEN or CF_API_TOKEN_FILE" >&2; exit 1; fi
REGION=${REGION:-europe-west3}
WORKER_NAME=${WORKER_NAME:-jobs-digest-proxy}
HOST="$SUBDOMAIN.$CF_ZONE"
API=https://api.cloudflare.com/client/v4
cf() { curl -sS -H "Authorization: Bearer $TOKEN" "$@"; }
ok() { local r; r=$(cat); jq -e '.success' <<<"$r" >/dev/null || { echo "Cloudflare error: $(jq -c .errors <<<"$r")" >&2; exit 1; }; }

ORIGIN=$(gcloud run services describe jobs-digest-dashboard --region="$REGION" --project="$PROJECT_ID" --format='value(status.url)' | sed 's#https://##')
[ -n "$ORIGIN" ] || { echo "Dashboard not deployed yet" >&2; exit 1; }
ZONE_ID=$(cf "$API/zones?name=$CF_ZONE" | jq -r '.result[0].id // empty')
ACCOUNT_ID=$(cf "$API/zones?name=$CF_ZONE" | jq -r '.result[0].account.id // empty')
[ -n "$ZONE_ID" ] || { echo "Zone $CF_ZONE not found for this token" >&2; exit 1; }
DIR=$(cd "$(dirname "$0")/.." && pwd)

echo "==> Worker $WORKER_NAME -> $ORIGIN"
cf -X PUT "$API/accounts/$ACCOUNT_ID/workers/scripts/$WORKER_NAME" \
  -F "metadata={\"main_module\":\"worker.js\",\"compatibility_date\":\"2026-12-01\",\"bindings\":[{\"type\":\"plain_text\",\"name\":\"ORIGIN\",\"text\":\"$ORIGIN\"}]};type=application/json" \
  -F "worker.js=@$DIR/cloudflare/worker.js;type=application/javascript+module" | ok

echo "==> Route $HOST/*"
if ! cf "$API/zones/$ZONE_ID/workers/routes" | jq -e --arg p "$HOST/*" '.result[] | select(.pattern == $p)' >/dev/null; then
  cf -X POST "$API/zones/$ZONE_ID/workers/routes" -H 'Content-Type: application/json' \
    --data "{\"pattern\":\"$HOST/*\",\"script\":\"$WORKER_NAME\"}" | ok
fi

echo "==> DNS $HOST (proxied placeholder record; the Worker answers every request)"
if [ "$(cf "$API/zones/$ZONE_ID/dns_records?name=$HOST" | jq '.result | length')" = 0 ]; then
  cf -X POST "$API/zones/$ZONE_ID/dns_records" -H 'Content-Type: application/json' \
    --data "{\"type\":\"A\",\"name\":\"$SUBDOMAIN\",\"content\":\"192.0.2.1\",\"proxied\":true,\"comment\":\"Jobs digest dashboard via Worker\"}" | ok
else
  echo "    $HOST already has a DNS record; left unchanged. It must be proxied (orange cloud) for the Worker to answer."
fi

if [ -n "${GITHUB_REPO:-}" ]; then
  printf '%s' "https://$HOST" | gh secret set DASHBOARD_URL --repo "$GITHUB_REPO" >/dev/null
  echo "==> DASHBOARD_URL secret set; it reaches the worker on its next deploy."
fi
echo "Done: https://$HOST"
