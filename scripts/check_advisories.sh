#!/usr/bin/env bash
# Fail when a lock that runs holds a package with a published advisory that its
# allow-list does not record, or when an allow-list records an advisory that no
# lock holds any more (a stale line: remove it).
#
# - uv: the repository's root uv.lock (the release image and the compose `abi`
#   service install it) and the Nexus API's, against
#   .github/advisories-allowlist.txt. Needs uv 0.12 or later (`uv audit`, its
#   JSON report) and python3.
# - npm: the Nexus apps' pnpm-lock.yaml, production dependencies, moderate and
#   above, against .github/npm-advisories-allowlist.txt. Needs pnpm and python3.
#
# Both need network access (OSV, the npm registry).
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
allowlist="$root/.github/advisories-allowlist.txt"
npm_allowlist="$root/.github/npm-advisories-allowlist.txt"
nexus="$root/libs/naas-abi/naas_abi/apps/nexus"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

ids=()
args=()
while read -r id mode _; do
  case "$id" in ""|\#*) continue ;; esac
  case "$mode" in
    ignore) args+=(--ignore "$id") ;;
    until-fixed) args+=(--ignore-until-fixed "$id") ;;
    *) echo "$allowlist: unknown mode '$mode' for $id" >&2; exit 2 ;;
  esac
  ids+=("$id")
done < "$allowlist"

status=0
reports=()
for project in "$root" "$nexus/apps/api"; do
  echo "== ${project#"$root"/}: uv.lock"
  (cd "$project" && uv audit --frozen --preview-features audit-command "${args[@]}") || status=1
  # The same audit with nothing ignored, as JSON, to find the stale lines below.
  # The text report names each advisory by one id only (uv 0.13 leaves its aliases
  # out); the JSON one gives its id, display id and aliases.
  report="$work/uv-${#reports[@]}.json"
  reports+=("$report")
  (cd "$project" && uv audit --frozen --preview-features audit-command,json-output \
    --output-format json) > "$report" 2>"$work/uv-audit.err" || true
done

# An allow-listed advisory that no audited lock reports, by any of its names, is
# stale. Whole ids: PYSEC-2026-1325 is not PYSEC-2026-13250.
python3 - "$allowlist" "${reports[@]}" <<'PY' || status=1
import json
import sys

allowlist_path, *report_paths = sys.argv[1:]
reported = set()
for path in report_paths:
    try:
        with open(path) as file:
            vulnerabilities = json.load(file)["vulnerabilities"]
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f"uv audit gave no JSON report ({path}): {error}")
    for vulnerability in vulnerabilities:
        reported.add(vulnerability.get("id"))
        reported.add(vulnerability.get("display_id"))
        reported.update(vulnerability.get("aliases") or ())

stale = False
with open(allowlist_path) as file:
    for line in file:
        fields = line.split()
        if not fields or fields[0].startswith("#"):
            continue
        if fields[0] not in reported:
            print(
                f"{allowlist_path}: {fields[0]} matches no lock any more: remove its line",
                file=sys.stderr,
            )
            stale = True
sys.exit(1 if stale else 0)
PY

echo "== ${nexus#"$root"/}: pnpm-lock.yaml (production dependencies)"
# pnpm exits non-zero whenever it finds an advisory: the report decides.
(cd "$nexus" && pnpm audit --prod --audit-level=moderate --json) > "$work/pnpm.json" || true
python3 - "$work/pnpm.json" "$npm_allowlist" <<'PY' || status=1
import json
import sys

report_path, allowlist_path = sys.argv[1:]
try:
    with open(report_path) as file:
        advisories = json.load(file)["advisories"].values()
except (OSError, ValueError, KeyError) as error:
    sys.exit(f"pnpm audit gave no report: {error}")

allowed = {}
with open(allowlist_path) as file:
    for line in file:
        fields = line.split()
        if not fields or fields[0].startswith("#"):
            continue
        if len(fields) < 2 or fields[1] not in ("ignore", "until-fixed"):
            sys.exit(f"{allowlist_path}: unknown mode for {fields[0]}")
        allowed[fields[0]] = fields[1]

failed = False
found = set()
for advisory in advisories:
    ghsa = advisory.get("github_advisory_id") or str(advisory.get("id"))
    found.add(ghsa)
    if advisory["severity"] not in ("moderate", "high", "critical"):
        continue
    mode = allowed.get(ghsa)
    unfixed = advisory.get("patched_versions") == "<0.0.0"
    if mode == "ignore" or (mode == "until-fixed" and unfixed):
        continue
    versions = sorted({finding["version"] for finding in advisory["findings"]})
    print(
        f"{advisory['severity']}: {advisory['module_name']} {', '.join(versions)}"
        f" ({ghsa}, fixed in {advisory['patched_versions']}): {advisory['title']}"
    )
    failed = True

for ghsa in sorted(set(allowed) - found):
    print(f"{allowlist_path}: {ghsa} matches no package any more: remove its line")
    failed = True

if not failed:
    print("No advisory at moderate or above that the allow-list does not record.")
sys.exit(1 if failed else 0)
PY

exit "$status"
