#!/bin/sh
set -eu

if [ -z "${NEXUS_API_URL:-}" ]; then
  echo "ERROR: NEXUS_API_URL is required (example: https://api.example.com)"
  exit 1
fi

case "${NEXUS_API_URL}" in
  http://*|https://*) ;;
  *)
    echo "ERROR: NEXUS_API_URL must start with http:// or https://"
    exit 1
    ;;
esac

NEXUS_ENV="${NEXUS_ENV:-cloudflare}"
NEXUS_WS_PATH="${NEXUS_WS_PATH:-/ws/socket.io}"
NEXUS_FRONTEND_URL="${NEXUS_FRONTEND_URL:-}"

DEV_APP_URLS_JSON="{}"
if [ "${NEXUS_ENV}" = "local" ] && [ -n "${NEXUS_DEV_APP_URLS:-}" ]; then
  DEV_APP_URLS_JSON="$(node -e "
const raw = process.env.NEXUS_DEV_APP_URLS || '';
const out = {};
for (const part of raw.split(',')) {
  const trimmed = part.trim();
  const eq = trimmed.indexOf('=');
  if (eq <= 0) continue;
  const id = trimmed.slice(0, eq).trim();
  const target = trimmed.slice(eq + 1).trim();
  if (id && target) out[id] = target;
}
process.stdout.write(JSON.stringify(out));
")"
fi

# Merge — do not replace — and write devAppUrls here: Next may run this script
# after the inline layout config, so the map must not depend on script order.
cat >/app/apps/web/public/runtime-config.js <<EOF
window.__NEXUS_RUNTIME_CONFIG__ = {
  ...(window.__NEXUS_RUNTIME_CONFIG__ || {}),
  apiUrl: "${NEXUS_API_URL}",
  env: "${NEXUS_ENV}",
  websocketPath: "${NEXUS_WS_PATH}",
  frontendUrl: "${NEXUS_FRONTEND_URL}",
  devAppUrls: ${DEV_APP_URLS_JSON}
};
EOF

exec "$@"
