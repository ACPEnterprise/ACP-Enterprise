#!/usr/bin/env bash
set -Eeuo pipefail

# Restart only the caller-owned disposable six-cycle backend.  The runner
# passes cycle metadata for evidence correlation; the compose project and
# private env file remain explicit runtime custody inputs.
: "${PAYROLL_QUALIFICATION_COMPOSE_PROJECT:?PAYROLL_QUALIFICATION_COMPOSE_PROJECT is required}"
: "${PAYROLL_QUALIFICATION_ENV_FILE:?PAYROLL_QUALIFICATION_ENV_FILE is required}"
: "${PAYROLL_QUALIFICATION_COMPOSE_FILE:?PAYROLL_QUALIFICATION_COMPOSE_FILE is required}"

compose_files=(--file "$PAYROLL_QUALIFICATION_COMPOSE_FILE")
if [[ -n "${PAYROLL_QUALIFICATION_COMPOSE_OVERRIDE:-}" ]]; then
  : "${PAYROLL_QUALIFICATION_COMPOSE_OVERRIDE:?PAYROLL_QUALIFICATION_COMPOSE_OVERRIDE is required when set}"
  compose_files+=(--file "$PAYROLL_QUALIFICATION_COMPOSE_OVERRIDE")
fi

docker compose \
  --project-name "$PAYROLL_QUALIFICATION_COMPOSE_PROJECT" \
  "${compose_files[@]}" \
  --env-file "$PAYROLL_QUALIFICATION_ENV_FILE" \
  restart backend >/dev/null
docker compose \
  --project-name "$PAYROLL_QUALIFICATION_COMPOSE_PROJECT" \
  "${compose_files[@]}" \
  --env-file "$PAYROLL_QUALIFICATION_ENV_FILE" \
  up --detach --wait backend >/dev/null
