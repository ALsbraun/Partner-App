#!/usr/bin/env bash
# The Dockerfile is the only source of truth for the Python version in CI.
set -euo pipefail
version=$(sed -nE 's/^FROM[[:space:]]+python:([0-9]+\.[0-9]+(\.[0-9]+)?)(-[^@[:space:]]+)?(@sha256:[0-9a-f]{64})?[[:space:]]*$/\1/p' Dockerfile)
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]; then
  echo 'Could not extract a single stable Python version from Dockerfile.' >&2
  exit 1
fi
printf '%s\n' "$version"
