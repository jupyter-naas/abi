#!/usr/bin/env bash
# Render OpenShell's chart with ABI's values and check the result.
#
# 1. Pulls the chart at the pinned version and checks its OCI digest.
# 2. Renders it with values.yaml (offline: the Agent Sandbox preflight is off)
#    and runs check_rendered.py, which must pass.
# 3. Renders it again with one bad value at a time (telemetry on, an image
#    without digest, shared workspaces, no runtime class, no operator mode,
#    another roles claim) and expects check_rendered.py to fail on each.
#
# Needs helm (CI pins it) and a Python with PyYAML: set PYTHON to another
# command (CI uses `uv run --no-project --with pyyaml==6.0.3 python`).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHART="oci://quay.io/ai-openshell/charts/openshell"
CHART_VERSION="0.1.10"
CHART_DIGEST="sha256:b6f9327acd42c9f4628628c76c33b4264b5b7445c34eaaf57b9256b5e0c1fa5f"
PYTHON="${PYTHON:-python3}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

pulled="$(helm pull "$CHART" --version "$CHART_VERSION" -d "$work" 2>&1)"
echo "$pulled"
digest="$(awk '/^Digest:/ {print $2}' <<<"$pulled")"
if [[ "$digest" != "$CHART_DIGEST" ]]; then
  echo "FAIL: chart $CHART_VERSION has digest ${digest:-none}, expected $CHART_DIGEST" >&2
  exit 1
fi
tgz="$work/openshell-$CHART_VERSION.tgz"

render() {
  helm template openshell "$tgz" --namespace openshell \
    -f "$HERE/values.yaml" --set agentSandbox.preflight.enabled=false "$@"
}

echo "== ABI's values"
render >"$work/abi.yaml"
$PYTHON "$HERE/check_rendered.py" "$work/abi.yaml"

# Each bad value, and a word that the failure must name.
bad=(
  "server.telemetryEnabled=true|OPENSHELL_TELEMETRY_ENABLED"
  "gateway.image.digest=|has no digest"
  "supervisor.image.digest=|has no digest"
  "server.drivers.kubernetes.workspaceMode=shared|workspace_mode"
  "server.defaultRuntimeClassName=|default_runtime_class_name"
  "gatewayConfig.openshell\\.gateway\\.mtls_auth.operator_enabled=false|operator_enabled"
  "server.oidc.rolesClaim=roles|roles_claim"
)
for item in "${bad[@]}"; do
  setting="${item%%|*}"
  expected="${item#*|}"
  echo "== --set $setting (must fail)"
  render --set "$setting" >"$work/bad.yaml"
  if out="$($PYTHON "$HERE/check_rendered.py" "$work/bad.yaml")"; then
    echo "FAIL: the check passed with --set $setting" >&2
    exit 1
  fi
  if ! grep -q -- "$expected" <<<"$out"; then
    echo "FAIL: the check failed with --set $setting, but not on $expected:" >&2
    echo "$out" >&2
    exit 1
  fi
  grep -- "$expected" <<<"$out" | head -2
done
echo "OK: the check passes with ABI's values and fails on each bad value"
