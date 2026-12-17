#!/usr/bin/env bash
set -Eeuo pipefail

# Build and exercise the assembled application in a disposable Compose project.
# This is deliberately separate from the protected Beta release workflow.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.application-acceptance.yml"
QUALIFICATION_CANDIDATE="${OM2B_SERVING_SHA:-$(git -C "$ROOT_DIR" rev-parse HEAD)}"
if [[ ! "$QUALIFICATION_CANDIDATE" =~ ^[0-9a-f]{40}$ ]]; then
  echo "qualification candidate must be a full lowercase Git SHA" >&2
  exit 1
fi
if [[ -n "${ACCEPTANCE_APP_VERSION:-}" && "$ACCEPTANCE_APP_VERSION" != "$QUALIFICATION_CANDIDATE" ]]; then
  echo "ACCEPTANCE_APP_VERSION must match the exact qualification candidate" >&2
  exit 1
fi
export ACCEPTANCE_APP_VERSION="$QUALIFICATION_CANDIDATE"
COMPOSE_FILES=(--file "$COMPOSE_FILE")
if [[ -n "${ACCEPTANCE_COMPOSE_OVERRIDE:-}" ]]; then
  if [[ ! -f "$ACCEPTANCE_COMPOSE_OVERRIDE" ]]; then
    echo "acceptance Compose override was not found" >&2
    exit 1
  fi
  COMPOSE_FILES+=(--file "$ACCEPTANCE_COMPOSE_OVERRIDE")
fi
PROJECT="acp_application_acceptance_$$"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/acp-application-acceptance.XXXXXX")"
RUNTIME_CUSTODY_DIR="$(mktemp -d "${TMPDIR:-/tmp}/twelvehats-runtime-custody.XXXXXX")"
chmod 700 "$RUNTIME_CUSTODY_DIR"
ENV_FILE="$RUNTIME_CUSTODY_DIR/compose.env"
CREDENTIAL_FILE="$RUNTIME_CUSTODY_DIR/owner-credentials.json"
TECHNICIAN_CREDENTIAL_FILE="$RUNTIME_CUSTODY_DIR/technician-credentials.json"
SMOKE_TOKEN_FILE="$RUNTIME_CUSTODY_DIR/smoke-token"
OWNER_SESSION_BUNDLE_FILE="$RUNTIME_CUSTODY_DIR/api-owner-session-bundle.json"
BROWSER_OWNER_SESSION_BUNDLE_FILE="$RUNTIME_CUSTODY_DIR/browser-owner-session-bundle.json"
TECHNICIAN_SESSION_BUNDLE_FILE="$RUNTIME_CUSTODY_DIR/technician-session-bundle.json"
RECEIPT_FILE="$WORK_DIR/acceptance-receipt.json"
SMOKE_CUSTODY_VOLUME="${PROJECT}-smoke-custody"
PRINCIPAL_CUSTODY_VOLUME="${PROJECT}-principal-custody"

cleanup() {
  set +e
  docker compose --project-name "$PROJECT" "${COMPOSE_FILES[@]}" --env-file "$ENV_FILE" down --volumes --remove-orphans >/dev/null 2>&1
  docker volume rm "$SMOKE_CUSTODY_VOLUME" "$PRINCIPAL_CUSTODY_VOLUME" >/dev/null 2>&1 || true
  rm -rf "$RUNTIME_CUSTODY_DIR"
  if [[ "${ACCEPTANCE_PRESERVE_RUNTIME:-false}" == "true" ]]; then
    echo "acceptance runtime preserved: project=$PROJECT work_dir=$WORK_DIR" >&2
    return
  fi
  rm -rf "$WORK_DIR"
}

on_exit() {
  status=$?
  if [[ "$status" -ne 0 ]]; then
    docker compose --project-name "$PROJECT" --file "$COMPOSE_FILE" --env-file "$ENV_FILE" logs --no-color --tail=120 backend frontend >&2 || true
    while IFS= read -r log_path; do
      echo "--- acceptance child log: $log_path ---" >&2
      tail -80 "$log_path" >&2 || true
    done < <(find "$WORK_DIR" -type f -name '*.log' -print 2>/dev/null)
  fi
  cleanup
  exit "$status"
}
trap on_exit EXIT

secure_browser_output_parent() {
  local output_parent="$1"
  mkdir -p "$output_parent"
  # A caller may intentionally place a mode-0600 receipt directly in /tmp.
  # Never chmod a broad system temporary root; private child directories still
  # receive 0700 protection.
  if [[ "$output_parent" != "/" && "$output_parent" != "/tmp" && "$output_parent" != "${TMPDIR:-/tmp}" ]]; then
    chmod 700 "$output_parent"
  fi
}

# Disposable qualification runs may overlap with protected preview stacks or
# another QA session.  Never assume the historical 15432/18181 defaults are
# free; select loopback-only ports when callers do not provide explicit ones.
reserve_loopback_port() {
  python3 - <<'PY'
import socket

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
}

if [[ -z "${ACCEPTANCE_POSTGRES_PORT:-}" ]]; then
  export ACCEPTANCE_POSTGRES_PORT="$(reserve_loopback_port)"
fi
if [[ -z "${ACCEPTANCE_FRONTEND_PORT:-}" || "${ACCEPTANCE_FRONTEND_PORT}" == "0" ]]; then
  ACCEPTANCE_FRONTEND_PORT="$(reserve_loopback_port)"
fi
# Compose interpolation reads the process environment before it reads the
# private credentials file.  Export both dynamically selected ports so the
# published bindings are present even when the caller did not provide them.
export ACCEPTANCE_FRONTEND_PORT ACCEPTANCE_POSTGRES_PORT

docker volume create --label "com.twelvehats.acceptance.project=$PROJECT" \
  "$SMOKE_CUSTODY_VOLUME" >/dev/null
docker volume create --label "com.twelvehats.acceptance.project=$PROJECT" \
  "$PRINCIPAL_CUSTODY_VOLUME" >/dev/null

umask 077
admin_password="$(openssl rand -hex 32)"
app_password="$(openssl rand -hex 32)"
migrate_password="$(openssl rand -hex 32)"
backup_password="$(openssl rand -hex 32)"
owner_password="$(openssl rand -hex 32)Aa1!"
identity_onboarding_delivery_keyring="$(python3 -c 'import base64, json, secrets; print(json.dumps({"acceptance": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()}))')"
payroll_input_encryption_keyring="$(python3 -c 'import base64, json, secrets; print(json.dumps({"acceptance": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()}))')"
frontend_port="${ACCEPTANCE_FRONTEND_PORT:-18181}"
owner_email="${ACCEPTANCE_OWNER_EMAIL:-acceptance-owner@example.invalid}"
if [[ "${SYNTHETIC_DEMO_ACCEPTANCE:-false}" == "true" ]]; then
  synthetic_demo_email="${SYNTHETIC_DEMO_OWNER_EMAIL:-synthetic-demo-reviewer@example.invalid}"
  synthetic_demo_password="$(openssl rand -hex 32)Aa1!"
fi

printf '%s\n' \
  "ACCEPTANCE_ADMIN_PASSWORD=$admin_password" \
  "ACCEPTANCE_APP_PASSWORD=$app_password" \
  "ACCEPTANCE_MIGRATE_PASSWORD=$migrate_password" \
  "ACCEPTANCE_BACKUP_PASSWORD=$backup_password" \
  "ACCEPTANCE_OWNER_PASSWORD=$owner_password" \
  "ACCEPTANCE_APP_VERSION=$ACCEPTANCE_APP_VERSION" \
  "ACCEPTANCE_OWNER_EMAIL=$owner_email" \
  "IDENTITY_ONBOARDING_DELIVERY_KEYS=$identity_onboarding_delivery_keyring" \
  "IDENTITY_ONBOARDING_ACTIVE_DELIVERY_KID=acceptance" \
  "IDENTITY_ONBOARDING_DELIVERY_PROVIDER=owner-mediated-acceptance" \
  "PAYROLL_INPUT_ENCRYPTION_KEYS=$payroll_input_encryption_keyring" \
  "PAYROLL_INPUT_ACTIVE_KID=acceptance" \
  "SYNTHETIC_DEMO_OWNER_EMAIL=${synthetic_demo_email:-}" \
  "SYNTHETIC_DEMO_OWNER_PASSWORD=${synthetic_demo_password:-}" \
  "ACCEPTANCE_COMPANY_NAME=${ACCEPTANCE_COMPANY_NAME:-TwelveHats Isolated Acceptance}" \
  "ACCEPTANCE_COMPANY_CODE=${ACCEPTANCE_COMPANY_CODE:-ACCEPTANCE}" \
  "QBO_HISTORICAL_ARCHIVE_HOST=${QBO_HISTORICAL_ARCHIVE_HOST:-}" \
  "ACCEPTANCE_FRONTEND_PORT=$frontend_port" \
  "ACCEPTANCE_POSTGRES_PORT=$ACCEPTANCE_POSTGRES_PORT" >"$ENV_FILE"

printf '%s\n' '{"email":"'"$owner_email"'","password":"'"$owner_password"'"}' >"$CREDENTIAL_FILE"
chmod 600 "$ENV_FILE" "$CREDENTIAL_FILE"

compose() {
  docker compose --project-name "$PROJECT" "${COMPOSE_FILES[@]}" --env-file "$ENV_FILE" "$@"
}

PYTHON_BIN="$ROOT_DIR/backend/.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN=python3
fi

compose up --detach --wait postgres redis
compose run --rm provision-roles
compose run --rm migrate
compose run --rm bootstrap
# Re-running supported bootstrap must be a safe no-op; it must not duplicate
# permissions, roles, memberships, or the initial company.
compose run --rm bootstrap
if [[ "${SYNTHETIC_DEMO_ACCEPTANCE:-false}" == "true" ]]; then
  demo_seed_output="$({
    compose run --rm --no-deps \
      --volume "$ROOT_DIR/docs/legal/TwelveHats_NDA_v1.0_Approved_Source.md:/app/docs/legal/TwelveHats_NDA_v1.0_Approved_Source.md:ro" \
      backend python -m scripts.seed_synthetic_demo_acceptance
  })"
  demo_seed_json="$(printf '%s\n' "$demo_seed_output" | awk '/^\{/{line=$0} END{print line}')"
  if ! jq -e '.status == "PASS"' >/dev/null <<<"$demo_seed_json"; then
    echo "synthetic Demo acceptance fixture did not PASS" >&2
    echo "$demo_seed_output" >&2
    exit 1
  fi
  demo_company_id="$(jq -r '.demo_company_id' <<<"$demo_seed_json")"
  foreign_company_id="$(jq -r '.foreign_company_id' <<<"$demo_seed_json")"
  if [[ ! "$demo_company_id" =~ ^[0-9a-f-]{36}$ || ! "$foreign_company_id" =~ ^[0-9a-f-]{36}$ ]]; then
    echo "synthetic Demo acceptance fixture returned invalid tenant identities" >&2
    exit 1
  fi
  export SYNTHETIC_DEMO_COMPANY_ID="$demo_company_id"
  export SYNTHETIC_DEMO_FOREIGN_COMPANY_ID="$foreign_company_id"
  printf '%s\n' \
    '{"email":"'"$synthetic_demo_email"'","password":"'"$synthetic_demo_password"'"}' \
    >"$RUNTIME_CUSTODY_DIR/synthetic-demo-credentials.json"
  chmod 600 "$RUNTIME_CUSTODY_DIR/synthetic-demo-credentials.json"
fi
compose up --detach --wait backend frontend

published_frontend_port="$frontend_port"
if [[ -z "$published_frontend_port" ]]; then
  echo "frontend did not publish port 80" >&2
  compose ps >&2
  exit 1
fi
echo "frontend published port: $published_frontend_port"

for attempt in {1..30}; do
  if curl --fail --silent "http://127.0.0.1:${published_frontend_port}/healthz" >/dev/null; then
    break
  fi
  if [[ "$attempt" -eq 30 ]]; then
    echo "frontend did not become reachable through its published port" >&2
    compose ps >&2
    compose port frontend 80 >&2
    exit 1
  fi
  sleep 1
done
curl --fail --silent --show-error "http://127.0.0.1:${published_frontend_port}/health/ready" >/dev/null

if [[ "${SYNTHETIC_INTELLIGENCE_BROWSER_ACCEPTANCE:-false}" == "true" ]]; then
  intelligence_output="${SYNTHETIC_INTELLIGENCE_OUTPUT:-$WORK_DIR/synthetic-intelligence-browser-acceptance.json}"
  secure_browser_output_parent "$(dirname "$intelligence_output")"
  OM2B_SERVING_SHA="$QUALIFICATION_CANDIDATE" \
    node "$ROOT_DIR/frontend/tests/synthetic-intelligence-onboarding-browser.mjs" \
      "http://127.0.0.1:${published_frontend_port}" \
      "$RUNTIME_CUSTODY_DIR/synthetic-demo-credentials.json" \
      "$intelligence_output" \
      "$SYNTHETIC_DEMO_COMPANY_ID" \
      "$SYNTHETIC_DEMO_FOREIGN_COMPANY_ID" \
      "TwelveHats Demo Services"
  node "$ROOT_DIR/frontend/tests/verify-synthetic-intelligence-receipt.mjs" \
    "$intelligence_output" "$QUALIFICATION_CANDIDATE"
  chmod 600 "$intelligence_output"
  echo "Synthetic intelligence authenticated browser acceptance: PASS ($intelligence_output)"
fi

acceptance_args=()
if [[ "${REVENUE_CYCLE_ACCEPTANCE:-false}" == "true" \
  && "${REVENUE_CYCLE_BROWSER_ACCEPTANCE:-true}" == "true" ]]; then
  acceptance_args+=(--revenue-cycle)
fi
if [[ "${GOLDEN_WORKFLOW_ACCEPTANCE:-false}" == "true" ]]; then
  # Golden material lineage uses its dedicated governed Price Book snapshot;
  # keep it separate from the revenue-cycle MATERIAL fixture so the rendered
  # inventory reservation and issue remain bound to one source identity.
  acceptance_args+=(--revenue-cycle)
  acceptance_args+=(--price-book-fixture)
  acceptance_args+=(--golden-workflow)
fi
if [[ "${CSR_DISPATCH_BROWSER_ACCEPTANCE:-false}" == "true" ]]; then
  # The rendered CSR sidecar attaches an approved Price Book estimate to the
  # newly created Job. Seed only the disposable governed fixture it consumes;
  # this does not activate or publish any production price.
  acceptance_args+=(--price-book-fixture)
  acceptance_args+=(--inventory-fixture)
fi
if [[ "${ACCOUNTING_SOURCE_POSTING_ACCEPTANCE:-false}" == "true" ]]; then
  acceptance_args+=(--revenue-cycle)
  acceptance_args+=(--accounting-source-posting)
fi
if [[ -n "${GOLDEN_WORKFLOW_RECEIPT:-}" ]]; then
  acceptance_args+=(--golden-receipt "${GOLDEN_WORKFLOW_RECEIPT}")
fi

acceptance_command=(
  "$PYTHON_BIN"
  "$ROOT_DIR/scripts/application-integration-acceptance.py"
)
if (( ${#acceptance_args[@]} > 0 )); then
  acceptance_command+=("${acceptance_args[@]}")
fi
"${acceptance_command[@]}" \
  --base-url "http://127.0.0.1:${published_frontend_port}" \
  --credential-file "$CREDENTIAL_FILE" \
  --receipt "$RECEIPT_FILE" \
  --smoke-token-file "$SMOKE_TOKEN_FILE" \
  --session-bundle-file "$OWNER_SESSION_BUNDLE_FILE" \
  --technician-credential-file "$TECHNICIAN_CREDENTIAL_FILE"

# Optional complete Employee onboarding qualification. This deliberately runs
# after the ordinary application acceptance in the same disposable tenant so
# employee acceptance cannot be inferred from commercial company onboarding.
if [[ "${EMPLOYEE_ONBOARDING_BROWSER_ACCEPTANCE:-false}" == "true" ]]; then
  employee_onboarding_output="${EMPLOYEE_ONBOARDING_OUTPUT:-$WORK_DIR/employee-onboarding-browser-acceptance.json}"
  secure_browser_output_parent "$(dirname "$employee_onboarding_output")"
  OM2B_SERVING_SHA="$QUALIFICATION_CANDIDATE" \
    node "$ROOT_DIR/frontend/tests/employee-onboarding-browser.mjs" \
      "http://127.0.0.1:${published_frontend_port}" \
      "$CREDENTIAL_FILE" \
      "$RECEIPT_FILE" \
      "$employee_onboarding_output"
  chmod 600 "$employee_onboarding_output"
  echo "Employee onboarding authenticated browser acceptance: PASS ($employee_onboarding_output)"
fi

if [[ -n "${QBO_HISTORICAL_ARCHIVE_HOST:-}" ]]; then
  browser_output="${ACCEPTANCE_BROWSER_OUTPUT:-$WORK_DIR/qbo-historical-browser-acceptance.json}"
  secure_browser_output_parent "$(dirname "$browser_output")"
  OM2B_SERVING_SHA="$QUALIFICATION_CANDIDATE" \
    QBO_HISTORICAL_ACCEPTANCE=true \
    node "$ROOT_DIR/frontend/tests/real-browser-workflow.mjs" \
      "http://127.0.0.1:${published_frontend_port}" \
      "$CREDENTIAL_FILE" \
      "$RECEIPT_FILE" \
      "$browser_output" \
      qbo-historical
  chmod 600 "$browser_output"
  echo "QBO historical authenticated browser acceptance: PASS ($browser_output)"
fi

if [[ "${PAYROLL_BROWSER_ACCEPTANCE:-false}" == "true" ]]; then
  browser_output="${ACCEPTANCE_BROWSER_OUTPUT:-$WORK_DIR/payroll-browser-acceptance.json}"
  secure_browser_output_parent "$(dirname "$browser_output")"
  OM2B_SERVING_SHA="$QUALIFICATION_CANDIDATE" \
    PAYROLL_ACCEPTANCE=true \
    node "$ROOT_DIR/frontend/tests/real-browser-workflow.mjs" \
      "http://127.0.0.1:${published_frontend_port}" \
      "$CREDENTIAL_FILE" \
      "$RECEIPT_FILE" \
      "$browser_output" \
      payroll
  chmod 600 "$browser_output"
  echo "Payroll authenticated browser acceptance: PASS ($browser_output)"
fi

if [[ "${REVENUE_CYCLE_ACCEPTANCE:-false}" == "true" ]]; then
  browser_output="${ACCEPTANCE_BROWSER_OUTPUT:-$WORK_DIR/revenue-cycle-browser-acceptance.json}"
  secure_browser_output_parent "$(dirname "$browser_output")"
  OM2B_SERVING_SHA="$QUALIFICATION_CANDIDATE" \
    REVENUE_CYCLE_ACCEPTANCE=true \
    node "$ROOT_DIR/frontend/tests/real-browser-workflow.mjs" \
      "http://127.0.0.1:${published_frontend_port}" \
      "$CREDENTIAL_FILE" \
      "$RECEIPT_FILE" \
      "$browser_output" \
      revenue-cycle
  chmod 600 "$browser_output"
  echo "Revenue-cycle authenticated browser acceptance: PASS ($browser_output)"
elif [[ "${REVENUE_CYCLE_ACCEPTANCE:-false}" == "true" ]]; then
  echo "Revenue-cycle browser acceptance: DEFERRED (API-only qualification requested; independent rendered acceptance remains required)"
fi

if [[ "${GOLDEN_BROWSER_ACCEPTANCE:-false}" == "true" && "${GOLDEN_WORKFLOW_CAMPAIGN:-false}" != "true" ]]; then
  browser_output="${GOLDEN_BROWSER_OUTPUT:-${ACCEPTANCE_BROWSER_OUTPUT:-$WORK_DIR/golden-workflow-browser-acceptance.json}}"
  secure_browser_output_parent "$(dirname "$browser_output")"
  OM2B_SERVING_SHA="$QUALIFICATION_CANDIDATE" \
    node "$ROOT_DIR/frontend/tests/golden-workflow-browser.mjs" \
      "http://127.0.0.1:${published_frontend_port}" \
      "$CREDENTIAL_FILE" \
      "$TECHNICIAN_CREDENTIAL_FILE" \
      "$RECEIPT_FILE" \
      "$browser_output"
  chmod 600 "$browser_output"
  echo "Golden Workflow authenticated browser acceptance: PASS ($browser_output)"
  if [[ "${ACCOUNTING_SOURCE_POSTING_ACCEPTANCE:-false}" == "true" ]]; then
    "$PYTHON_BIN" "$ROOT_DIR/scripts/post-golden-browser-accounting.py" \
      --base-url "http://127.0.0.1:${published_frontend_port}" \
      --credential-file "$CREDENTIAL_FILE" \
      --receipt "$RECEIPT_FILE" \
      --browser-receipt "$browser_output"
  fi
fi

# Optional complete rendered CSR -> booking -> dispatch qualification.  The
# existing Golden runner intentionally starts from a governed seeded job; this
# sidecar exercises the missing customer/location/booking/dispatch mutations
# through the rendered application before its own persistence readback.  It is
# opt-in so the normal integration smoke remains fast.
if [[ "${CSR_DISPATCH_BROWSER_ACCEPTANCE:-false}" == "true" ]]; then
  browser_output="${CSR_DISPATCH_BROWSER_OUTPUT:-$WORK_DIR/csr-dispatch-browser-acceptance.json}"
  secure_browser_output_parent "$(dirname "$browser_output")"
  OM2B_SERVING_SHA="$QUALIFICATION_CANDIDATE" \
    node "$ROOT_DIR/frontend/tests/csr-dispatch-browser-mutation.cjs" \
      "http://127.0.0.1:${published_frontend_port}" \
      "$CREDENTIAL_FILE" \
      "$TECHNICIAN_CREDENTIAL_FILE" \
      "$RECEIPT_FILE" \
      "$browser_output"
  chmod 600 "$browser_output"
  echo "CSR/dispatch authenticated browser acceptance: PASS ($browser_output)"
fi

# Optional full Golden campaign. The campaign runs in this same disposable
# runtime, but each scenario gets its own API setup, technician credential
# custody, rendered browser session, and hashed artifacts. It is intentionally
# explicit so the normal one-scenario qualification remains fast.
if [[ "${GOLDEN_WORKFLOW_CAMPAIGN:-false}" == "true" ]]; then
  campaign_manifest="${GOLDEN_WORKFLOW_MANIFEST:-$WORK_DIR/golden-workflow-manifest.json}"
  campaign_output="${GOLDEN_WORKFLOW_OUTPUT:-$WORK_DIR/golden-workflow-campaign}"
  campaign_command=(
    "$PYTHON_BIN" "$ROOT_DIR/scripts/golden_workflow_qualification.py"
    --manifest "$campaign_manifest"
    --credentials "$CREDENTIAL_FILE"
    --output-dir "$campaign_output"
    --repo-root "$ROOT_DIR"
  )
  if [[ "${GOLDEN_WORKFLOW_COMPOSITE_CUSTOMER_PATH:-false}" == "true" ]]; then
    campaign_command+=(--composite-customer-path)
  fi
  if [[ "${GOLDEN_WORKFLOW_SKIP_MANIFEST_BUILD:-false}" == "true" ]]; then
    if [[ ! -s "$campaign_manifest" ]]; then
      echo "GOLDEN_WORKFLOW_SKIP_MANIFEST_BUILD=true requires a non-empty existing manifest" >&2
      exit 1
    fi
  else
    "$PYTHON_BIN" "$ROOT_DIR/scripts/build-golden-workflow-scenario-manifest.py" \
      --candidate "$QUALIFICATION_CANDIDATE" \
      --base-url "http://127.0.0.1:${published_frontend_port}" \
      --count "${GOLDEN_WORKFLOW_SCENARIO_COUNT:-100}" \
      --output "$campaign_manifest"
  fi
  GOLDEN_REUSE_OWNER_TOKEN=true \
  GOLDEN_OWNER_TOKEN_FILE="$SMOKE_TOKEN_FILE" \
  GOLDEN_API_SESSION_BUNDLE_FILE="$OWNER_SESSION_BUNDLE_FILE" \
  GOLDEN_OWNER_SESSION_BUNDLE_FILE="$BROWSER_OWNER_SESSION_BUNDLE_FILE" \
  GOLDEN_TECHNICIAN_SESSION_BUNDLE_FILE="$TECHNICIAN_SESSION_BUNDLE_FILE" \
  "${campaign_command[@]}"
  echo "Golden Workflow rendered campaign: PASS ($campaign_output)"
fi

# Keep a caller-requested, mode-0600 copy of the authenticated acceptance
# receipt before the disposable Compose project is removed.  The default
# remains ephemeral so credentials and session material are not retained.
"$PYTHON_BIN" "$ROOT_DIR/scripts/evidence_secret_guard.py" \
  --path "$WORK_DIR" --repository-root "$ROOT_DIR"
if [[ -n "${ACCEPTANCE_RECEIPT_OUTPUT:-}" ]]; then
  secure_browser_output_parent "$(dirname "$ACCEPTANCE_RECEIPT_OUTPUT")"
  cp "$RECEIPT_FILE" "$ACCEPTANCE_RECEIPT_OUTPUT"
  chmod 600 "$ACCEPTANCE_RECEIPT_OUTPUT"
  echo "Acceptance receipt preserved: $ACCEPTANCE_RECEIPT_OUTPUT"
fi

# Host-created files are owned by the host-side user.  Stage the token through
# stdin into a file created by the actual non-root backend identity so a
# read-only bind mount preserves mode 0600 without requiring root or changing
# the application container identity.  The token value is never printed.
runtime_uid="$(compose run --rm --no-deps backend id -u)"
runtime_gid="$(compose run --rm --no-deps backend id -g)"
compose run --rm --no-deps --user 0:0 \
  --volume "$SMOKE_CUSTODY_VOLUME:/run/acceptance-custody" \
  --entrypoint /bin/sh \
  --env CUSTODY_UID="$runtime_uid" --env CUSTODY_GID="$runtime_gid" \
  backend -eu -c \
  'chown "$CUSTODY_UID:$CUSTODY_GID" /run/acceptance-custody && chmod 700 /run/acceptance-custody'
compose run --rm --no-deps --user 0:0 \
  --volume "$PRINCIPAL_CUSTODY_VOLUME:/run/acp-release" \
  --entrypoint /bin/sh \
  --env CUSTODY_UID="$runtime_uid" --env CUSTODY_GID="$runtime_gid" \
  backend -eu -c \
  'chown "$CUSTODY_UID:$CUSTODY_GID" /run/acp-release && chmod 700 /run/acp-release'
compose run --rm --no-deps --user "$runtime_uid:$runtime_gid" \
  --volume "$SMOKE_CUSTODY_VOLUME:/run/acceptance-custody" \
  --entrypoint /bin/sh backend -eu -c '
    umask 077
    cat > /run/acceptance-custody/runtime-smoke-token
    chmod 600 /run/acceptance-custody/runtime-smoke-token
    test -f /run/acceptance-custody/runtime-smoke-token
    test "$(stat -c %a /run/acceptance-custody/runtime-smoke-token)" = 600
    test -r /run/acceptance-custody/runtime-smoke-token
  ' <"$SMOKE_TOKEN_FILE"
compose run --rm --no-deps --user "$runtime_uid:$runtime_gid" \
  --volume "$SMOKE_CUSTODY_VOLUME:/run/acceptance-custody:ro" \
  --entrypoint /bin/sh backend -eu -c '
    test -r /run/acceptance-custody/runtime-smoke-token
    test "$(stat -c %a /run/acceptance-custody/runtime-smoke-token)" = 600
  '
echo "smoke token custody: PASS (container-owned volume, runtime UID/GID $runtime_uid/$runtime_gid, mode 0600, readable non-root)"

smoke_company_id="$(jq -r '.company_id' "$RECEIPT_FILE")"
smoke_branch_id="$(jq -r '.branch_id' "$RECEIPT_FILE")"
smoke_denied_company_id="$($PYTHON_BIN -c 'import uuid; print(uuid.uuid4())')"
for smoke_check in authentication authorization tenant-isolation; do
  case "$smoke_check" in
    authentication)
      smoke_path=/api/v1/authorization/companies
      ;;
    authorization)
      smoke_path=/api/v1/customers
      ;;
    tenant-isolation)
      smoke_path=/api/v1/customers
      ;;
  esac
  echo "protected principal smoke: $smoke_check"
  compose run --rm --no-deps --no-TTY \
    --user "$runtime_uid:$runtime_gid" \
    --volume "$SMOKE_CUSTODY_VOLUME:/run/acceptance-custody:ro" \
    --env SMOKE_BASE_URL=http://frontend \
    --env SMOKE_COMPANY_ID="$smoke_company_id" \
    --env SMOKE_BRANCH_ID="$smoke_branch_id" \
    --env SMOKE_DENIED_COMPANY_ID="$smoke_denied_company_id" \
    --env SMOKE_DENIED_BRANCH_ID="$smoke_branch_id" \
    backend python /app/scripts/protected_smoke_check.py \
    --check "$smoke_check" \
    --path "$smoke_path" \
    --credential-file /run/acceptance-custody/runtime-smoke-token
done

# Restart the assembled services, then perform a fresh authenticated readback.
compose restart backend frontend
for attempt in {1..30}; do
  if curl --fail --silent "http://127.0.0.1:${published_frontend_port}/health/ready" >/dev/null; then
    break
  fi
  if [[ "$attempt" -eq 30 ]]; then
    echo "assembled runtime did not recover after restart" >&2
    compose ps >&2
    exit 1
  fi
  sleep 1
done
"$PYTHON_BIN" "$ROOT_DIR/scripts/application-integration-acceptance.py" \
  --base-url "http://127.0.0.1:${published_frontend_port}" \
  --credential-file "$CREDENTIAL_FILE" \
  --receipt "$RECEIPT_FILE" \
  --readback

# Exercise the actual protected principal lifecycle under the assembled
# acp_app runtime.  Principal tokens use a disposable container-owned volume;
# host directory ownership cannot affect non-root runtime access.

actor_output="$(compose run --rm --no-deps --no-TTY \
  --env SMOKE_COMPANY_ID="$smoke_company_id" \
  --volume "$PRINCIPAL_CUSTODY_VOLUME:/run/acp-release" \
  backend python -m scripts.provision_beta_release_actor \
  --company-id "$smoke_company_id" --minutes 5)"
actor_json="$(printf '%s\n' "$actor_output" | awk '/^\{/{line=$0} END{print line}')"
if [[ -z "$actor_json" ]]; then
  echo "release actor provisioning produced no metadata" >&2
  exit 1
fi
actor_session="$(printf '%s' "$actor_json" | jq -r '.session_id')"
if [[ -z "$actor_session" || "$actor_session" == "null" ]]; then
  echo "release actor provisioning did not return a session reference" >&2
  exit 1
fi

reader_output="$(compose run --rm --no-deps --no-TTY \
  --env SMOKE_COMPANY_ID="$smoke_company_id" \
  --volume "$PRINCIPAL_CUSTODY_VOLUME:/run/acp-release" \
  --entrypoint /bin/sh backend -eu -c '
    ACP_RELEASE_ACTOR_TOKEN="$(cat /run/acp-release/release-actor/access-token)"
    export ACP_RELEASE_ACTOR_TOKEN
    python -m scripts.provision_acceptance_readonly_principal \
      --company-id "$SMOKE_COMPANY_ID" \
      --minutes 5 \
      --token-output /run/acp-release/acceptance-reader/access-token
    unset ACP_RELEASE_ACTOR_TOKEN
  ')"
reader_json="$(printf '%s\n' "$reader_output" | awk '/^\{/{line=$0} END{print line}')"
reader_id="$(printf '%s' "$reader_json" | jq -r '.principal_id')"
reader_created="$(printf '%s' "$reader_json" | jq -r '.created')"
if [[ -z "$reader_id" || "$reader_id" == "null" || "$reader_created" != "true" ]]; then
  echo "acceptance reader provisioning did not create a bounded principal" >&2
  exit 1
fi

replay_output="$(compose run --rm --no-deps --no-TTY \
  --env SMOKE_COMPANY_ID="$smoke_company_id" \
  --volume "$PRINCIPAL_CUSTODY_VOLUME:/run/acp-release" \
  --entrypoint /bin/sh backend -eu -c '
    ACP_RELEASE_ACTOR_TOKEN="$(cat /run/acp-release/release-actor/access-token)"
    export ACP_RELEASE_ACTOR_TOKEN
    python -m scripts.provision_acceptance_readonly_principal \
      --company-id "$SMOKE_COMPANY_ID" \
      --minutes 5 \
      --token-output /run/acp-release/acceptance-reader/access-token
    unset ACP_RELEASE_ACTOR_TOKEN
  ')"
replay_json="$(printf '%s\n' "$replay_output" | awk '/^\{/{line=$0} END{print line}')"
if [[ "$(printf '%s' "$replay_json" | jq -r '.principal_id')" != "$reader_id" \
  || "$(printf '%s' "$replay_json" | jq -r '.created')" != "false" ]]; then
  echo "acceptance reader replay was not idempotent" >&2
  exit 1
fi
echo "acceptance reader metadata: principal=$reader_id created=true,replay=false"

compose run --rm --no-deps --no-TTY \
  --env SMOKE_COMPANY_ID="$smoke_company_id" \
  --env ACP_ACCEPTANCE_PRINCIPAL_ID="$reader_id" \
  --volume "$PRINCIPAL_CUSTODY_VOLUME:/run/acp-release" \
  --entrypoint /bin/sh backend -eu -c '
    python - <<'PY'
import asyncio
import os
from datetime import timedelta
from uuid import UUID

from app import main as application_model_registry  # noqa: F401
from app.database.session import AsyncSessionFactory
from app.database.tenant_context import set_database_tenant_context
from app.platform.auth.errors import SessionInvalidError
from app.platform.auth.services import access_token_service, authentication_service
from app.platform.permissions.authorization import authorization_service
from app.platform.service_principals.service import (
    AcceptanceServicePrincipalService,
)
from app.platform.service_principals.release_actor import utc_now


async def main() -> None:
    company_id = UUID(os.environ["SMOKE_COMPANY_ID"])
    set_database_tenant_context(company_id)
    actor_token = open(
        "/run/acp-release/release-actor/access-token", encoding="utf-8"
    ).read().strip()
    actor_claims = access_token_service.decode(actor_token)
    async with AsyncSessionFactory() as session:
        authenticated = await authentication_service.validate_access_context(
            session, actor_claims
        )
        context = await authorization_service.resolve(
            session,
            authenticated=authenticated,
            company_id=company_id,
            branch_id=None,
        )
        await session.rollback()
        async with session.begin():
            issued = await AcceptanceServicePrincipalService().issue_session(
                session,
                context=context,
                principal_id=UUID(os.environ["ACP_ACCEPTANCE_PRINCIPAL_ID"]),
                lifetime=timedelta(minutes=5),
                now=utc_now() - timedelta(minutes=10),
            )
    try:
        async with AsyncSessionFactory() as session:
            await authentication_service.validate_access_context(
                session, access_token_service.decode(issued.access_token)
            )
    except SessionInvalidError:
        print("acceptance reader expiration enforcement: PASS")
    else:
        raise SystemExit("expired acceptance reader session was accepted")


asyncio.run(main())
PY
  '

compose run --rm --no-deps --no-TTY \
  --volume "$PRINCIPAL_CUSTODY_VOLUME:/run/acp-release:ro" \
  --env SMOKE_COMPANY_ID="$smoke_company_id" \
  backend python - <<'PY'
import asyncio
import os
from pathlib import Path
from uuid import UUID

from app import main as application_model_registry  # noqa: F401
from app.database.session import AsyncSessionFactory
from app.database.tenant_context import set_database_tenant_context
from app.platform.auth.services import access_token_service, authentication_service


async def main() -> None:
    set_database_tenant_context(UUID(os.environ["SMOKE_COMPANY_ID"]))
    token = Path(
        "/run/acp-release/acceptance-reader/access-token"
    ).read_text().strip()
    claims = access_token_service.decode(token)
    async with AsyncSessionFactory() as session:
        await authentication_service.validate_access_context(session, claims)
    print("acceptance reader token authentication: PASS")


asyncio.run(main())
PY

for smoke_check in authentication authorization tenant-isolation; do
  case "$smoke_check" in
    authentication)
      smoke_path=/api/v1/authorization/companies
      ;;
    authorization|tenant-isolation)
      smoke_path=/api/v1/workforce/employees
      ;;
  esac
  echo "acceptance reader smoke: $smoke_check"
  compose run --rm --no-deps --no-TTY \
    --volume "$PRINCIPAL_CUSTODY_VOLUME:/run/acp-release:ro" \
    --env SMOKE_BASE_URL=http://frontend \
    --env SMOKE_COMPANY_ID="$smoke_company_id" \
    --env SMOKE_BRANCH_ID="$smoke_branch_id" \
    --env SMOKE_DENIED_COMPANY_ID="$smoke_denied_company_id" \
    --env SMOKE_DENIED_BRANCH_ID="$smoke_branch_id" \
    backend python /app/scripts/protected_smoke_check.py \
    --check "$smoke_check" \
    --path "$smoke_path" \
    --credential-file /run/acp-release/acceptance-reader/access-token
done

revoke_reader_output="$(compose run --rm --no-deps --no-TTY \
  --env SMOKE_COMPANY_ID="$smoke_company_id" \
  --env ACP_ACCEPTANCE_PRINCIPAL_ID="$reader_id" \
  --volume "$PRINCIPAL_CUSTODY_VOLUME:/run/acp-release" \
  --entrypoint /bin/sh backend -eu -c '
    ACP_RELEASE_ACTOR_TOKEN="$(cat /run/acp-release/release-actor/access-token)"
    export ACP_RELEASE_ACTOR_TOKEN
    python -m scripts.revoke_acceptance_readonly_principal \
      --company-id "$SMOKE_COMPANY_ID" \
      --principal-id "$ACP_ACCEPTANCE_PRINCIPAL_ID"
    unset ACP_RELEASE_ACTOR_TOKEN
  ')"
if ! printf '%s\n' "$revoke_reader_output" | grep -q '"state": "revoked"'; then
  echo "acceptance reader revocation did not complete" >&2
  exit 1
fi

compose run --rm --no-deps --no-TTY \
  --env SMOKE_COMPANY_ID="$smoke_company_id" \
  --volume "$PRINCIPAL_CUSTODY_VOLUME:/run/acp-release" \
  backend python -m scripts.revoke_beta_release_actor \
  --company-id "$smoke_company_id"
echo "protected principal lifecycle: PASS (provision, issue, replay, smoke, revoke, cleanup)"

# Prove the runtime identity, role attributes, and RLS posture from inside the
# actual backend.  A username-only assertion is insufficient: an elevated
# role could make the rest of the acceptance evidence meaningless.
compose run --rm --no-deps --no-TTY backend python - <<'PY'
import asyncio
from sqlalchemy import text
from app.database.session import AsyncSessionFactory

async def main():
    async with AsyncSessionFactory() as session:
        identity = await session.execute(text("""
            SELECT current_user,
                   current_setting('row_security'),
                   current_setting('app.company_id', true),
                   r.rolsuper,
                   r.rolcreaterole,
                   r.rolcreatedb,
                   r.rolreplication,
                   r.rolbypassrls
            FROM pg_roles AS r
            WHERE r.rolname = current_user
        """))
        row = identity.one()
        if row[0] != "acp_app":
            raise SystemExit(f"unexpected runtime database identity: {row[0]}")
        if row[1] != "on":
            raise SystemExit(f"row security is not enabled: {row[1]}")
        if any(row[index] for index in range(3, 8)):
            raise SystemExit("acp_app has an elevated PostgreSQL role attribute")
        print("runtime database identity, least privilege, and row security: PASS")

asyncio.run(main())
PY

# Prove the image contains every executable used by the governed database,
# runtime, and protected-smoke paths. The HTTP acceptance above exercises the
# real routes; this check prevents a release image from silently omitting a
# verifier or substituting a host-only checkout.
compose run --rm --no-deps --no-TTY backend python - <<'PY'
from pathlib import Path

executables = (
    Path("/app/scripts/protected-database-security-probe.py"),
    Path("/app/scripts/protected-runtime-check.py"),
    Path("/app/scripts/protected-smoke-check.py"),
    Path("/app/scripts/protected_smoke_check.py"),
)
missing = [str(path) for path in executables if not path.is_file()]
if missing:
    raise SystemExit(f"release executable(s) missing from backend image: {missing}")
import scripts.protected_smoke_check  # noqa: F401

print("backend security and smoke executables plus import: PASS")

PY

# Exercise the real backup principal and an isolated restore. The backup
# identity is separate from the runtime identity and is never used by the
# application. Restore is performed with the disposable database administrator
# into a second database so the running application database is untouched.
backup_dump="$WORK_DIR/application-backup.dump"
printf '%s\n' "$backup_password" | compose run --rm --no-deps --no-TTY postgres \
  sh -eu -c '
    IFS= read -r PGPASSWORD
    export PGPASSWORD
    exec pg_dump --host postgres --username acp_backup --dbname acp_application_acceptance \
      --format=custom --no-owner --no-acl
  ' >"$backup_dump"
if [[ ! -s "$backup_dump" ]]; then
  echo "backup principal produced an empty dump" >&2
  exit 1
fi
compose exec --no-TTY postgres sh -eu -c '
  export PGPASSWORD="$POSTGRES_PASSWORD"
  psql -v ON_ERROR_STOP=1 -U acceptance_admin -d postgres \
    -c "CREATE DATABASE acceptance_restore"
'
compose exec --no-TTY postgres sh -eu -c '
  export PGPASSWORD="$POSTGRES_PASSWORD"
  exec pg_restore --host 127.0.0.1 --username acceptance_admin --dbname acceptance_restore \
    --no-owner --no-acl --exit-on-error
' <"$backup_dump"
restored_tables="$(compose exec --no-TTY postgres sh -eu -c '
  export PGPASSWORD="$POSTGRES_PASSWORD"
  psql --host 127.0.0.1 --username acceptance_admin --dbname acceptance_restore \
    --tuples-only --no-align --command \
    "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname = '"'"'public'"'"'"
')"
if [[ "${restored_tables//[[:space:]]/}" -le 0 ]]; then
  echo "isolated restore did not contain application tables" >&2
  exit 1
fi
echo "backup and isolated restore: PASS ($restored_tables public tables)"

printf '%s\n' 'application integration acceptance: PASS'
