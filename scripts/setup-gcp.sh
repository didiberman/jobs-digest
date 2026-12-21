#!/usr/bin/env bash
# Bootstrap APIs, secret values and GitHub settings. See infra/README.md for Terraform.
#
# Required environment:
#   PROJECT_ID           Google Cloud project to deploy into (must exist, billing enabled)
#   GITHUB_REPO          owner/name of your copy of this repository
#   EMAIL_TO             where digests and alerts are sent
#   SMTP_USER            Gmail address that sends them
# Secrets (value in the variable, or a path in the *_FILE variant; never printed):
#   APIFY_TOKEN / APIFY_TOKEN_FILE
#   OPENROUTER_KEY / OPENROUTER_KEY_FILE
#   GMAIL_APP_PASSWORD / GMAIL_APP_PASSWORD_FILE
#   DASHBOARD_PASSWORD / DASHBOARD_PASSWORD_FILE    (min 8 characters; only a scrypt hash is stored)
# Optional:
#   REGION (europe-west3)  SCHEDULE_TIMEZONE (Europe/Berlin)  DASHBOARD_URL (custom domain, e.g. https://jobs.example.com)
#   STATE_BUCKET (<project>-jobs-digest-state)  BUILD_BUCKET (<project>-jobs-digest-build)
#   OPENROUTER_SECRET (jobs-digest-openrouter): reuse an existing Secret Manager secret holding the key
#
# Needs: gcloud (logged in as a project owner), gh (logged in with admin access to GITHUB_REPO), python3.
set -euo pipefail

need() { [ -n "${!1:-}" ] || { echo "Missing $1" >&2; exit 1; }; }
secret_value() {  # prints the value of $1 or the contents of ${1}_FILE
  local name=$1 file_var="${1}_FILE"
  if [ -n "${!name:-}" ]; then printf '%s' "${!name}"
  elif [ -n "${!file_var:-}" ]; then tr -d '\r\n' < "${!file_var}"
  else echo "Missing $name or $file_var" >&2; exit 1; fi
}
for v in PROJECT_ID GITHUB_REPO EMAIL_TO SMTP_USER; do need "$v"; done
REGION=${REGION:-europe-west3}
SCHEDULE_TIMEZONE=${SCHEDULE_TIMEZONE:-Europe/Berlin}
STATE_BUCKET=${STATE_BUCKET:-$PROJECT_ID-jobs-digest-state}
BUILD_BUCKET=${BUILD_BUCKET:-$PROJECT_ID-jobs-digest-build}
OPENROUTER_SECRET=${OPENROUTER_SECRET:-jobs-digest-openrouter}
P=(--project="$PROJECT_ID" --quiet)
NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
SA() { echo "jobs-digest-$1@$PROJECT_ID.iam.gserviceaccount.com"; }
step() { echo "==> $*"; }

step "Enabling APIs"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  cloudscheduler.googleapis.com secretmanager.googleapis.com iamcredentials.googleapis.com sts.googleapis.com \
  storage.googleapis.com serviceusage.googleapis.com iam.googleapis.com "${P[@]}"

step "Secrets"
put_secret() {  # name, value on stdin
  if gcloud secrets describe "$1" "${P[@]}" >/dev/null 2>&1; then
    gcloud secrets versions add "$1" --data-file=- "${P[@]}" >/dev/null
  else
    gcloud secrets create "$1" --replication-policy=automatic --data-file=- "${P[@]}" >/dev/null
  fi
}
secret_value APIFY_TOKEN | put_secret jobs-digest-apify
secret_value GMAIL_APP_PASSWORD | put_secret jobs-digest-gmail
if [ -n "${OPENROUTER_KEY:-}${OPENROUTER_KEY_FILE:-}" ]; then secret_value OPENROUTER_KEY | put_secret "$OPENROUTER_SECRET"
else gcloud secrets describe "$OPENROUTER_SECRET" "${P[@]}" >/dev/null || { echo "Missing OPENROUTER_KEY" >&2; exit 1; }; fi
# The dollar signs are literal separators in the stored password format.
# shellcheck disable=SC2016
secret_value DASHBOARD_PASSWORD | python3 -c '
import base64, hashlib, os, sys
pw = sys.stdin.read().encode()
if len(pw) < 8: sys.exit("DASHBOARD_PASSWORD must be at least 8 characters")
salt = os.urandom(16)
h = hashlib.scrypt(pw, salt=salt, n=2**14, r=8, p=1, dklen=32)
sys.stdout.write("scrypt$16384$8$1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode())' |
  put_secret jobs-digest-dashboard-password
gcloud secrets describe jobs-digest-dashboard-session "${P[@]}" >/dev/null 2>&1 ||
  python3 -c 'import secrets, sys; sys.stdout.write(secrets.token_urlsafe(48))' | put_secret jobs-digest-dashboard-session

step "GitHub repository secrets and variables"
gh_secret() { printf '%s' "$2" | gh secret set "$1" --repo "$GITHUB_REPO" >/dev/null; }
gh_secret GCP_PROJECT_ID "$PROJECT_ID"
gh_secret GCP_PROJECT_NUMBER "$NUMBER"
gh_secret STATE_BUCKET "$STATE_BUCKET"
gh_secret BUILD_BUCKET "$BUILD_BUCKET"
gh_secret EMAIL_TO "$EMAIL_TO"
gh_secret SMTP_USER "$SMTP_USER"
gh_secret DASHBOARD_URL "${DASHBOARD_URL:-}"
gh variable set GCP_REGION --body "$REGION" --repo "$GITHUB_REPO" >/dev/null
gh variable set SCHEDULE_TIMEZONE --body "$SCHEDULE_TIMEZONE" --repo "$GITHUB_REPO" >/dev/null
gh variable set OPENROUTER_SECRET --body "$OPENROUTER_SECRET" --repo "$GITHUB_REPO" >/dev/null

echo
echo "Bootstrap complete. Continue with infra/README.md before running the release workflow."
