#!/usr/bin/env bash
# Optional: put a Google login (Cloudflare Access) in front of the dashboard. Safe to re-run.
# Run after setup-cloudflare.sh. Free on Cloudflare's Zero Trust Free plan (up to 50 users).
#
# Before running (one time, in the browsers):
#   1. dash.cloudflare.com -> Zero Trust: pick a team name (gives <team>.cloudflareaccess.com), Free plan.
#   2. The Cloudflare token needs, on top of setup-cloudflare.sh's permissions:
#        Account > Access: Apps and Policies: Edit
#        Account > Access: Organizations, Identity Providers, and Groups: Edit
#   3. Google Cloud console -> APIs & Services -> Credentials -> OAuth client ID (Web application):
#        origin   https://<team>.cloudflareaccess.com
#        redirect https://<team>.cloudflareaccess.com/cdn-cgi/access/callback
#
# Required environment:
#   CF_API_TOKEN / CF_API_TOKEN_FILE       Cloudflare token (never printed)
#   CF_ZONE, SUBDOMAIN                     as for setup-cloudflare.sh (dashboard at SUBDOMAIN.CF_ZONE)
#   ACCESS_EMAILS                          Google accounts allowed in, comma-separated
#   GOOGLE_CLIENT_ID                       from step 3
#   GOOGLE_CLIENT_SECRET / GOOGLE_CLIENT_SECRET_FILE
#   GITHUB_REPO                            owner/name, to store the settings the dashboard checks
# Needs: curl, jq, gh. Afterwards redeploy the dashboard:  gh workflow run deploy.yml -f target=dashboard
set -euo pipefail
for v in CF_ZONE SUBDOMAIN ACCESS_EMAILS GOOGLE_CLIENT_ID GITHUB_REPO; do [ -n "${!v:-}" ] || { echo "Missing $v" >&2; exit 1; }; done
value() {  # $1 or the contents of ${1}_FILE
  local name=$1 file_var="${1}_FILE"
  if [ -n "${!name:-}" ]; then printf '%s' "${!name}"
  elif [ -n "${!file_var:-}" ]; then tr -d '\r\n' < "${!file_var}"
  else echo "Missing $name or $file_var" >&2; exit 1; fi
}
TOKEN=$(value CF_API_TOKEN)
SECRET=$(value GOOGLE_CLIENT_SECRET)
HOST="$SUBDOMAIN.$CF_ZONE"
# Only the dashboard (/app) is guarded; "/" is a public entry page with a "Continue with Google" button.
GUARDED="$HOST/app"
API=https://api.cloudflare.com/client/v4
cf() { curl -sS -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$@"; }
ok() { local r; r=$(cat); jq -e '.success' <<<"$r" >/dev/null || { echo "Cloudflare error: $(jq -c .errors <<<"$r")" >&2; exit 1; }; printf '%s' "$r"; }

ACCOUNT=$(cf "$API/zones?name=$CF_ZONE" | jq -r '.result[0].account.id // empty')
[ -n "$ACCOUNT" ] || { echo "Zone $CF_ZONE not found for this token" >&2; exit 1; }
A="$API/accounts/$ACCOUNT/access"
TEAM=$(cf "$A/organizations" | ok | jq -r '.result.auth_domain // empty')
[ -n "$TEAM" ] || { echo "Zero Trust is not set up yet (step 1)" >&2; exit 1; }
echo "==> Team domain $TEAM"

echo "==> Google login"
IDP_BODY=$(jq -n --arg id "$GOOGLE_CLIENT_ID" --arg secret "$SECRET" '{name: "Google", type: "google", config: {client_id: $id, client_secret: $secret}}')
IDP=$(cf "$A/identity_providers" | ok | jq -r '[.result[] | select(.type == "google")][0].id // empty')
if [ -n "$IDP" ]; then cf -X PUT "$A/identity_providers/$IDP" --data "$IDP_BODY" | ok >/dev/null
else IDP=$(cf -X POST "$A/identity_providers" --data "$IDP_BODY" | ok | jq -r '.result.id'); fi

echo "==> Access application for $GUARDED"
APP_BODY=$(jq -n --arg host "$GUARDED" --arg idp "$IDP" '{name: "Jobs digest dashboard", domain: $host, type: "self_hosted",
  session_duration: "24h", allowed_idps: [$idp], auto_redirect_to_identity: true, app_launcher_visible: false}')
APP=$(cf "$A/apps" | ok | jq -r --arg a "$GUARDED" --arg b "$HOST" '[.result[] | select(.domain == $a or .domain == $b)][0].id // empty')
if [ -n "$APP" ]; then RES=$(cf -X PUT "$A/apps/$APP" --data "$APP_BODY" | ok)
else RES=$(cf -X POST "$A/apps" --data "$APP_BODY" | ok); APP=$(jq -r '.result.id' <<<"$RES"); fi
AUD=$(jq -r '.result.aud' <<<"$RES")

echo "==> Allow only: $(tr ',' ' ' <<<"$ACCESS_EMAILS" | wc -w | tr -d ' ') Google account(s)"
POLICY_BODY=$(jq -n --arg emails "$ACCESS_EMAILS" '{name: "Allowed Google accounts", decision: "allow", precedence: 1,
  include: [$emails | split(",")[] | gsub("^\\s+|\\s+$"; "") | select(length > 0) | {email: {email: .}}]}')
POLICY=$(cf "$A/apps/$APP/policies" | ok | jq -r '[.result[] | select(.name == "Allowed Google accounts")][0].id // empty')
if [ -n "$POLICY" ]; then cf -X PUT "$A/apps/$APP/policies/$POLICY" --data "$POLICY_BODY" | ok >/dev/null
else cf -X POST "$A/apps/$APP/policies" --data "$POLICY_BODY" | ok >/dev/null; fi

echo "==> Settings the dashboard checks (GitHub secrets)"
printf '%s' "$TEAM" | gh secret set ACCESS_TEAM_DOMAIN --repo "$GITHUB_REPO" >/dev/null
printf '%s' "$AUD" | gh secret set ACCESS_AUD --repo "$GITHUB_REPO" >/dev/null
printf '%s' "$ACCESS_EMAILS" | gh secret set ACCESS_EMAILS --repo "$GITHUB_REPO" >/dev/null
echo "Done. Redeploy the dashboard so it starts checking the login:"
echo "  gh workflow run deploy.yml --repo $GITHUB_REPO -f target=dashboard"
