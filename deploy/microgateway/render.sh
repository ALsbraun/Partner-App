#!/usr/bin/env bash
# Render valid concrete manifests without committing the real hostname/email.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

mode=${1:-full}
case "$mode" in
  bootstrap) path=bootstrap ;;
  full) path=. ;;
  *) echo 'Usage: EVENT_HOST=... ACME_EMAIL=... bash deploy/microgateway/render.sh [bootstrap|full]' >&2; exit 2 ;;
esac

: "${EVENT_HOST:?Set EVENT_HOST to your public DNS hostname}"
: "${ACME_EMAIL:?Set ACME_EMAIL to your certificate contact email}"
[[ "$EVENT_HOST" =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$ && ${#EVENT_HOST} -le 253 && "$EVENT_HOST" != event.example.com ]] || {
  echo 'Use a real lower-case DNS hostname rather than an IP or the example hostname.' >&2; exit 2;
}
[[ "$ACME_EMAIL" =~ ^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$ && "$ACME_EMAIL" != admin@example.com ]] || {
  echo 'Use a real ACME contact email.' >&2; exit 2;
}

# The example host occurs in Gateway, HTTPRoute, Certificate, application BASE_URL
# and trusted X-Forwarded-Host. Restrict substitutions to the checked-in templates.
kubectl kustomize "$path" | sed \
  -e "s/event\.example\.com/${EVENT_HOST}/g" \
  -e "s/admin@example\.com/${ACME_EMAIL}/g"
