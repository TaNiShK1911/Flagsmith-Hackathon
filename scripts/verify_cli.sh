#!/usr/bin/env bash
set -euo pipefail

# Automated verification of Flagsmith CLI v2+ against a scratch flag `tt_probe`.
# Writes real command outputs and pass/fail results into docs/VERIFIED.md ONLY if
# CLI and required credentials are present; otherwise prints what is needed and exits non-zero.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
VERIFIED_FILE="$ROOT_DIR/docs/VERIFIED.md"

if ! command -v flagsmith >/dev/null 2>&1; then
  echo "ERROR: flagsmith CLI not found."
  echo "Install with:"
  echo "  curl -fsSL https://get.flagsmith.com | sh"
  echo "  # or: brew install Flagsmith/tap/flagsmith"
  exit 1
fi

missing=()
[[ -z "${FLAGSMITH_API_KEY:-}" ]] && missing+=("FLAGSMITH_API_KEY")
[[ -z "${FLAGSMITH_ENVIRONMENT:-}" ]] && missing+=("FLAGSMITH_ENVIRONMENT")
[[ -z "${FLAGSMITH_FREE_TIER_SEGMENT_ID:-}" ]] && missing+=("FLAGSMITH_FREE_TIER_SEGMENT_ID")

if [[ ${#missing[@]} -gt 0 ]]; then
  echo "ERROR: Missing required environment variables: ${missing[*]}"
  echo "Set them and re-run, leaving docs/VERIFIED.md unchanged:"
  echo "  export FLAGSMITH_API_KEY=<your-admin-or-write-api-key>"
  echo "  export FLAGSMITH_ENVIRONMENT=<your-client-side-env-key>"
  echo "  export FLAGSMITH_FREE_TIER_SEGMENT_ID=<your-segment-id>"
  exit 1
fi

ENV_ARG=(--environment "$FLAGSMITH_ENVIRONMENT" --no-input)
if [[ -n "${FLAGSMITH_PROJECT:-}" ]]; then
  ENV_ARG+=(--project "$FLAGSMITH_PROJECT")
fi

SEG_ID="$FLAGSMITH_FREE_TIER_SEGMENT_ID"
PROBE_STR="tt_probe"
PROBE_INT="tt_probe_int"

TMP_REPORT="$(mktemp)"
cleanup_tmp() { rm -f "$TMP_REPORT"; }
trap cleanup_tmp EXIT

{
  echo "# Verification Log"
  echo ""
  echo "Verified at (UTC): $(date -u +"%Y-%m-%dT%H:%M:%SZ")"
  echo ""
} > "$TMP_REPORT"

run_step() {
  local label="$1"
  shift
  echo "==> $label"
  local out
  if out="$("$@" 2>&1)"; then
    echo "PASS: $label"
    {
      echo "## PASS: $label"
      echo '```'
      echo "\$ $*"
      echo "$out"
      echo '```'
      echo ""
    } >> "$TMP_REPORT"
  else
    echo "FAIL: $label"
    echo "$out"
    {
      echo "## FAIL: $label"
      echo '```'
      echo "\$ $*"
      echo "$out"
      echo '```'
      echo ""
    } >> "$TMP_REPORT"
    cp "$TMP_REPORT" "$VERIFIED_FILE"
    exit 1
  fi
}

# Clean up any leftover scratch flags from a prior interrupted run
flagsmith feature delete "$PROBE_STR" "${ENV_ARG[@]}" --yes >/dev/null 2>&1 || true
flagsmith feature delete "$PROBE_INT" "${ENV_ARG[@]}" --yes >/dev/null 2>&1 || true

run_step "Version check" flagsmith --version
run_step "Flag list (--json)" flagsmith flag list --json "${ENV_ARG[@]}"
run_step "Create string scratch flag ($PROBE_STR)" flagsmith feature create "$PROBE_STR" --value "frontier" --enabled "${ENV_ARG[@]}"
run_step "Create integer scratch flag ($PROBE_INT)" flagsmith feature create "$PROBE_INT" --value "10" --enabled "${ENV_ARG[@]}"
run_step "Update string flag segment override" flagsmith flag update "$PROBE_STR" --value "mini" --segment "$SEG_ID" --yes "${ENV_ARG[@]}"
run_step "Update integer flag segment override (--type integer)" flagsmith flag update "$PROBE_INT" --value "3" --type integer --segment "$SEG_ID" --yes "${ENV_ARG[@]}"
run_step "Read string segment override back" flagsmith flag get "$PROBE_STR" --segment "$SEG_ID" --json "${ENV_ARG[@]}"
run_step "Read integer segment override back" flagsmith flag get "$PROBE_INT" --segment "$SEG_ID" --json "${ENV_ARG[@]}"
run_step "Delete string segment override" flagsmith flag delete "$PROBE_STR" --segment "$SEG_ID" --yes "${ENV_ARG[@]}"
run_step "Delete integer segment override" flagsmith flag delete "$PROBE_INT" --segment "$SEG_ID" --yes "${ENV_ARG[@]}"
run_step "Cleanup scratch flags" bash -c "flagsmith feature delete '$PROBE_STR' ${ENV_ARG[*]} --yes && flagsmith feature delete '$PROBE_INT' ${ENV_ARG[*]} --yes"

cp "$TMP_REPORT" "$VERIFIED_FILE"
echo "All Flagsmith CLI checks passed! Results written to docs/VERIFIED.md"
