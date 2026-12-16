#!/usr/bin/env bash
set -Eeuo pipefail

# Run the commercial onboarding browser contract in ten separate disposable
# synthetic Compose tenants. This script never points at Beta or any protected
# All County runtime.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.application-acceptance.yml"
COUNT="${COMMERCIAL_ONBOARDING_SCENARIO_COUNT:-10}"
BASE_FRONTEND_PORT="${COMMERCIAL_ONBOARDING_BASE_FRONTEND_PORT:-29181}"
OUTPUT_DIR="${COMMERCIAL_ONBOARDING_OUTPUT_DIR:-$ROOT_DIR/docs/quality/commercial-onboarding-qualification-20261215}"
SERVING_SHA="$(git -C "$ROOT_DIR" rev-parse HEAD)"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/twelvehats-commercial-onboarding.XXXXXX")"
PROJECTS=()

cleanup() {
  set +e
  for project in "${PROJECTS[@]}"; do
    docker compose --project-name "$project" --file "$COMPOSE_FILE" --env-file "$WORK_DIR/$project.env" down --volumes --remove-orphans >/dev/null 2>&1
  done
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT

cleanup_project() {
  local project="$1"
  docker compose --project-name "$project" --file "$COMPOSE_FILE" --env-file "$WORK_DIR/$project.env" down --volumes --remove-orphans >/dev/null 2>&1 || true
}

if [[ ! "$COUNT" =~ ^[0-9]+$ ]] || (( COUNT != 10 )); then
  echo "This qualification contract requires exactly 10 scenarios" >&2
  exit 2
fi
if [[ ! "$SERVING_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "unable to bind scenarios to an exact serving SHA" >&2
  exit 2
fi

umask 077
mkdir -p "$OUTPUT_DIR"
chmod 700 "$OUTPUT_DIR"
rm -f "$OUTPUT_DIR"/onboarding-*.json "$OUTPUT_DIR"/aggregate.json

for number in $(seq 1 "$COUNT"); do
  scenario_id="onboarding-$(printf '%02d' "$number")"
  project="twelvehats-commercial-onboarding-${number}-$$"
  PROJECTS+=("$project")
  frontend_port=$((BASE_FRONTEND_PORT + number - 1))
  postgres_port=$((BASE_FRONTEND_PORT + 100 + number - 1))
  company_name="TwelveHats Synthetic Onboarding ${number}"
  owner_email="onboarding-${number}@synthetic.invalid"
  # Keep each disposable tenant on its own private subnet.  The former
  # 10.250.0.0/16 range overlaps Docker Desktop's host address pools on some
  # development machines and fails before the tenant can be provisioned.
  subnet="172.29.${number}.0/24"
  env_file="$WORK_DIR/$project.env"
  override_file="$WORK_DIR/$project.override.yml"
  credentials_file="$WORK_DIR/$project-credentials.json"

  admin_password="$(openssl rand -hex 32)"
  app_password="$(openssl rand -hex 32)"
  migrate_password="$(openssl rand -hex 32)"
  backup_password="$(openssl rand -hex 32)"
  owner_password="$(openssl rand -hex 32)Aa1!"
  printf '%s\n' \
    "ACCEPTANCE_ADMIN_PASSWORD=$admin_password" \
    "ACCEPTANCE_APP_PASSWORD=$app_password" \
    "ACCEPTANCE_MIGRATE_PASSWORD=$migrate_password" \
    "ACCEPTANCE_BACKUP_PASSWORD=$backup_password" \
    "ACCEPTANCE_OWNER_PASSWORD=$owner_password" \
    "ACCEPTANCE_OWNER_EMAIL=$owner_email" \
    "ACCEPTANCE_COMPANY_NAME=$company_name" \
    "ACCEPTANCE_COMPANY_CODE=ONBOARDING${number}" \
    "ACCEPTANCE_APP_VERSION=$SERVING_SHA" \
    "ACCEPTANCE_POSTGRES_PORT=$postgres_port" \
    "ACCEPTANCE_FRONTEND_PORT=$frontend_port" >"$env_file"
  printf '%s\n' \
    'services:' \
    '  bootstrap:' \
    '    environment:' \
    '      BOOTSTRAP_COMPANY_NAME: ${ACCEPTANCE_COMPANY_NAME}' \
    '      BOOTSTRAP_COMPANY_CODE: ${ACCEPTANCE_COMPANY_CODE}' \
    '      BOOTSTRAP_ADMINISTRATOR_EMAIL: ${ACCEPTANCE_OWNER_EMAIL}' \
    '  backend:' \
    '    environment:' \
    '      APP_NAME: ${ACCEPTANCE_COMPANY_NAME} Onboarding Qualification' \
    '  migrate:' \
    '    environment:' \
    '      APP_NAME: ${ACCEPTANCE_COMPANY_NAME} Onboarding Qualification' \
    'networks:' \
    '  acceptance:' \
    '    ipam:' \
    '      config:' \
    "        - subnet: $subnet" >"$override_file"
  printf '%s\n' "{\"email\":\"$owner_email\",\"password\":\"$owner_password\"}" >"$credentials_file"
  chmod 600 "$env_file" "$override_file" "$credentials_file"

  compose() { docker compose --project-name "$project" --file "$COMPOSE_FILE" --file "$override_file" --env-file "$env_file" "$@"; }
  compose up --detach --wait postgres redis
  compose run --rm provision-roles
  compose run --rm migrate
  compose run --rm bootstrap
  compose up --detach --wait backend frontend
  for attempt in {1..30}; do
    if curl --fail --silent "http://127.0.0.1:${frontend_port}/health/ready" >/dev/null; then break; fi
    if [[ "$attempt" -eq 30 ]]; then echo "$scenario_id runtime did not become ready" >&2; exit 1; fi
    sleep 1
  done
  OM2B_SERVING_SHA="$SERVING_SHA" node "$ROOT_DIR/frontend/tests/commercial-onboarding-browser.mjs" \
    "http://127.0.0.1:${frontend_port}" "$credentials_file" "$OUTPUT_DIR/$scenario_id.json" "$company_name" "$scenario_id"
  echo "$scenario_id: PASS"
  # Keep the campaign sequential and bounded: completed disposable tenants do
  # not need to remain alive while later scenarios qualify. This prevents
  # resource pressure from turning a later browser login into an unexplained
  # infrastructure failure, while the EXIT trap still cleans every project if
  # a scenario fails closed.
  cleanup_project "$project"
done

python3 - "$OUTPUT_DIR" "$SERVING_SHA" <<'PY'
import hashlib
import json
import pathlib
import sys

out = pathlib.Path(sys.argv[1])
sha = sys.argv[2]
receipts = []
for path in sorted(out.glob("onboarding-*.json")):
    data = json.loads(path.read_text())
    receipts.append({
        "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "status": data.get("status"),
        "company_id": data.get("company_id"),
        "scenario_id": data.get("scenario_id"),
    })
passed = sum(item["status"] == "PASS" for item in receipts)
aggregate = {
    "schema": "twelvehats.synthetic-commercial-onboarding-campaign.v1",
    "contract": "commercial-onboarding-ten-company/v1",
    "serving_sha": sha,
    "required": 10,
    "executed": len(receipts),
    "passed": passed,
    "failed": len(receipts) - passed,
    "synthetic_only": True,
    "receipts": receipts,
    "status": "PASS" if len(receipts) == 10 and passed == 10 else "FAIL",
}
(out / "aggregate.json").write_text(json.dumps(aggregate, indent=2) + "\n")
(out / "aggregate.json").chmod(0o600)
if aggregate["status"] != "PASS":
    raise SystemExit(f"commercial onboarding campaign failed: {passed}/10")
print(f"commercial onboarding campaign: {passed}/10 PASS")
PY
