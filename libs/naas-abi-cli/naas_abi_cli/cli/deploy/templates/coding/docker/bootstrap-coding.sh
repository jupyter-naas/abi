#!/bin/sh
# One-shot bootstrap for the coding-workspaces stack (compose `coding-init`).
# Idempotent, safe to re-run on every `up`. By default it never fails the
# container (always exits 0) so abi/act-runner are not blocked by a transient
# hiccup; re-running `up` retries. With CODING_INIT_STRICT=1 (Dokploy) it exits
# 1 when an admin token is still missing at the end, so the deploy fails
# visibly instead of starting abi without it. It:
#   1. mints a Coder admin token of 30 days for the owner `coder-owner` made, and
#      a new one when the stored one ends within ten days (abi also renews its
#      own in the process: this is what it reads at its next start),
#   2. creates a Forgejo admin and mints an access token with the scopes abi
#      uses, not `all` (Forgejo CLI as `git`),
#   3. registers the Forgejo Actions runner with the shared 40-hex secret,
# writing the two tokens into a dotenv file abi reads at startup (its dotenv
# secret adapter reads the file, not compose-injected env): the host .env for
# `abi deploy local`, CODING_SECRETS_FILE on the coding_secrets volume for
# `abi deploy dokploy`.

log() { echo "[coding-init] $*"; }

# docker:cli is Alpine and ships neither curl nor jq.
if ! command -v curl >/dev/null 2>&1 || ! command -v jq >/dev/null 2>&1; then
  apk add --no-cache curl jq >/dev/null 2>&1 || log "WARN: could not install curl/jq"
fi

ENV_FILE="${CODING_SECRETS_FILE:-/host/.env}"
mkdir -p "$(dirname "$ENV_FILE")" && touch "$ENV_FILE"
CODER_URL="http://coder:7080"
FORGEJO_URL="http://forgejo:3000"
FORGEJO_ORG="${CODING_FORGEJO_ORG:-abi}"

# Resolve a service's container by its compose labels: this script's own
# project (read from its own container) and the service. The tokens it mints
# are handed to that container, so never to another project's, nor to a job or
# workspace that carries a Compose label (the Docker guards refuse those too).
# -q avoids docker --format go-templates, whose double braces would collide
# with the Jinja that renders this file at `abi deploy local` time.
# CODING_STACK_NETWORK narrows the lookup further when several stacks run on
# one Docker host (Dokploy).
NET_FILTER=""
[ -n "${CODING_STACK_NETWORK:-}" ] && NET_FILTER="--filter network=$CODING_STACK_NETWORK"
stack_container() {
  _project="$(docker inspect "$HOSTNAME" 2>/dev/null | jq -r '.[0].Config.Labels["com.docker.compose.project"] // empty' 2>/dev/null)"
  if [ -z "$_project" ]; then
    echo "[coding-init] WARN: own compose project unknown: $1 not looked up" >&2
    return 0
  fi
  # shellcheck disable=SC2086
  docker ps -q $NET_FILTER --filter "label=com.docker.compose.project=$_project" \
    --filter "label=com.docker.compose.service=$1" | head -1
}
fj() { docker exec -u git "$FJ_CID" "$@"; }
# The same, its stdin passed on: how a secret reaches Forgejo's CLI.
fj_in() { docker exec -i -u git "$FJ_CID" "$@"; }

# No secret goes on a command line: the arguments of every process are public
# on the host (`ps` lists the processes of every container). A header that
# holds one reaches curl in its config on stdin (`-K -`), a body on stdin
# (`--data-binary @-`).
# curl_auth HEADER CURL-ARGUMENTS...
curl_auth() {
  _header="$1"; shift
  printf 'header = "%s"\n' "$_header" | curl -K - "$@"
}
# The same with a body on stdin: the header then goes in a config file only
# this script reads (mktemp: mode 0600), removed after the call.
# curl_auth_body HEADER CURL-ARGUMENTS... < BODY
curl_auth_body() {
  _header="$1"; shift
  _config="$(mktemp)"
  chmod 600 "$_config"
  printf 'header = "%s"\n' "$_header" > "$_config"
  curl -K "$_config" --data-binary @- "$@"
  _status=$?
  rm -f "$_config"
  return "$_status"
}

# The scopes Forgejo lists for the admin token $1, found by its last eight
# characters among the admin's tokens (the token API takes basic auth only:
# the header in curl's config, never an argument). Empty when Forgejo does not
# answer, or does not list it.
fj_token_scopes() {
  _last8="$(printf '%s' "$1" | tail -c 8)"
  _basic="$(printf '%s:%s' "$FORGEJO_ADMIN_USERNAME" "$FORGEJO_ADMIN_PASSWORD" | base64 | tr -d '\n')"
  curl_auth "Authorization: Basic $_basic" -fsS \
    "$FORGEJO_URL/api/v1/users/$FORGEJO_ADMIN_USERNAME/tokens?limit=50" 2>/dev/null \
    | jq -r '.[] | "\(.token_last_eight) \(.scopes | join(","))"' 2>/dev/null \
    | while read -r _l8 _scopes; do [ "$_l8" = "$_last8" ] && echo "$_scopes"; done \
    | head -1
}

# Token names carry the time: a name already taken (a token minted before the
# secrets file was lost) would make the mint fail.
TOKEN_SUFFIX="$(date -u +%Y%m%d%H%M%S)"

# Set KEY=VALUE in ENV_FILE; never clobber an existing non-empty value.
set_env() {
  _k="$1"; _v="$2"
  if grep -qE "^${_k}=" "$ENV_FILE" 2>/dev/null; then
    _cur="$(grep -E "^${_k}=" "$ENV_FILE" | head -1 | cut -d= -f2-)"
    if [ -n "$_cur" ]; then log "$_k already set : keeping"; return 0; fi
    _tmp="$(mktemp)"; sed "s|^${_k}=.*|${_k}=${_v}|" "$ENV_FILE" > "$_tmp" && cat "$_tmp" > "$ENV_FILE"; rm -f "$_tmp"
  else
    printf '%s=%s\n' "$_k" "$_v" >> "$ENV_FILE"
  fi
  log "$_k written to $ENV_FILE"
}

env_has() { grep -qE "^$1=.+" "$ENV_FILE" 2>/dev/null; }
env_value() { grep -E "^$1=.+" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-; }

# Set KEY=VALUE in ENV_FILE, replacing a value already there.
replace_env() {
  _k="$1"; _v="$2"; _tmp="$(mktemp)"
  grep -vE "^${_k}=" "$ENV_FILE" > "$_tmp" 2>/dev/null || true
  printf '%s=%s\n' "$_k" "$_v" >> "$_tmp"
  cat "$_tmp" > "$ENV_FILE"
  rm -f "$_tmp"
}

wait_url() {
  _i=0
  while [ "$_i" -lt 90 ]; do
    curl -fsS "$1" >/dev/null 2>&1 && return 0
    _i=$((_i + 1)); sleep 2
  done
  return 1
}

# --------------------------------------------------------------------- Coder
# Whether the Coder admin token $1 is current: Coder takes it, it ends in more
# than ten days, and within the 30-day lifetime (a token of the one-year
# lifetime of before is replaced).
coder_token_current() {
  [ -n "$1" ] || return 1
  _ends="$(curl_auth "Coder-Session-Token: $1" -fsS \
    "$CODER_URL/api/v2/users/me/keys/${1%%-*}" 2>/dev/null \
    | jq -r '.expires_at // empty | sub("\\.[0-9]+"; "") | sub("[+]00:00$"; "Z") | fromdateiso8601' 2>/dev/null)"
  [ -n "$_ends" ] || return 1
  _left=$(( _ends - $(date +%s) ))
  [ "$_left" -gt 864000 ] && [ "$_left" -le 2678400 ]
}

# Mint a new Coder admin token when the stored one is not current. Token names
# carry the time, so a renewal never takes a name in use. The password goes on
# curl's stdin, a token in its config (curl_auth): never on a command line.
renew_coder_token() {
  TOKEN_SUFFIX="$(date -u +%Y%m%d%H%M%S)"
  log "waiting for Coder..."
  if ! wait_url "$CODER_URL/api/v2/buildinfo"; then
    log "WARN: Coder not reachable : skipping"
  elif coder_token_current "$(env_value CODER_ADMIN_TOKEN)"; then
    log "CODER_ADMIN_TOKEN current : keeping"
  else
    CODER_REPLACED="$(env_value CODER_ADMIN_TOKEN)"
    # The owner exists before Coder starts (the coder-owner service).
    SESSION="$(printf '{"email":"%s","password":"%s"}' "$CODER_ADMIN_EMAIL" "$CODER_ADMIN_PASSWORD" \
      | curl -fsS -X POST "$CODER_URL/api/v2/users/login" -H 'Content-Type: application/json' \
          --data-binary @- 2>/dev/null | jq -r '.session_token // empty')"
    if [ -n "$SESSION" ]; then
      # 30 days in nanoseconds (CODER_MAX_ADMIN_TOKEN_LIFETIME=720h).
      KEY="$(curl_auth "Coder-Session-Token: $SESSION" -fsS -X POST \
        "$CODER_URL/api/v2/users/me/keys/tokens" -H 'Content-Type: application/json' \
        -d "$(printf '{"token_name":"nexus-admin-%s","lifetime":2592000000000000}' "$TOKEN_SUFFIX")" \
        2>/dev/null | jq -r '.key // empty')"
      if [ -n "$KEY" ]; then
        replace_env CODER_ADMIN_TOKEN "$KEY"
        log "CODER_ADMIN_TOKEN written to $ENV_FILE"
        if [ -n "$CODER_REPLACED" ]; then
          log "  the token it replaces stays valid until its end: once abi has"
          log "  restarted, delete it in Coder (the owner's tokens, nexus-admin-*)"
        fi
      else
        log "WARN: Coder token mint failed"
      fi
    else
      log "WARN: Coder login failed"
    fi
  fi
}

# `coding-token-renew`: abi reads the Coder token at its start, and this script
# runs once at each `up`; the service runs it in this loop, which keeps the
# stored token renewed (and touches nothing else: no Docker, no Forgejo).
if [ "${CODING_RENEW_LOOP:-0}" = "1" ]; then
  log "keeping the Coder admin token current (every ${CODING_RENEW_INTERVAL:-21600}s)"
  while :; do
    renew_coder_token
    sleep "${CODING_RENEW_INTERVAL:-21600}" || exit 0
  done
fi
renew_coder_token

# ------------------------------------------------------------------- Forgejo
FJ_CID="$(stack_container forgejo)"
if [ -z "$FJ_CID" ]; then
  log "WARN: forgejo container not found : skipping Forgejo bootstrap"
else
  log "waiting for Forgejo..."
  wait_url "$FORGEJO_URL/api/v1/version" || log "WARN: Forgejo API slow; trying anyway"
  # Forgejo's CLI takes a password as an argument only: the admin is made
  # with a random one, and gets FORGEJO_ADMIN_PASSWORD through the API below.
  if fj forgejo admin user create --admin --username "$FORGEJO_ADMIN_USERNAME" \
       --email "$FORGEJO_ADMIN_EMAIL" --random-password --must-change-password=false \
       >/dev/null 2>&1; then
    log "Forgejo admin $FORGEJO_ADMIN_USERNAME created"
  else
    log "  (Forgejo admin already exists)"
  fi
  # The scopes abi uses: users (admin), organizations, repositories, pull
  # request comments, user lookups. Never `all`. A token with no
  # FORGEJO_ADMIN_TOKEN_SCOPES beside it is replaced only when Forgejo lists it
  # with scope `all` (an older bootstrap's): an operator's own token stays.
  FJ_SCOPES="write:admin,write:organization,write:repository,write:issue,read:user"
  STORED_SCOPES="$(env_value FORGEJO_ADMIN_TOKEN_SCOPES)"
  if env_has FORGEJO_ADMIN_TOKEN && [ -z "$STORED_SCOPES" ]; then
    case ",$(fj_token_scopes "$(env_value FORGEJO_ADMIN_TOKEN)")," in
      *,all,*)
        STORED_SCOPES=all
        log "FORGEJO_ADMIN_TOKEN has scope all (an older bootstrap's) : replacing it" ;;
      ,,)
        STORED_SCOPES=unknown
        log "FORGEJO_ADMIN_TOKEN scopes not readable : kept, read again at the next start" ;;
      *)
        STORED_SCOPES=own
        replace_env FORGEJO_ADMIN_TOKEN_SCOPES own
        log "FORGEJO_ADMIN_TOKEN is not this script's : keeping it" ;;
    esac
  fi
  if env_has FORGEJO_ADMIN_TOKEN && [ "$STORED_SCOPES" != all ]; then
    log "FORGEJO_ADMIN_TOKEN present : skipping token mint"
  else
    FJ_REPLACED="$(env_value FORGEJO_ADMIN_TOKEN)"
    TOK="$(fj forgejo admin user generate-access-token -u "$FORGEJO_ADMIN_USERNAME" \
           --raw --scopes write:admin,write:organization,write:repository,write:issue,read:user \
           --token-name "nexus-$TOKEN_SUFFIX" 2>/dev/null | tr -d '\r' | tail -1)"
    case "$TOK" in
      "" | *[!0-9a-f]*) log "WARN: Forgejo token mint failed" ;;
      *)
        replace_env FORGEJO_ADMIN_TOKEN "$TOK"
        replace_env FORGEJO_ADMIN_TOKEN_SCOPES "$FJ_SCOPES"
        log "FORGEJO_ADMIN_TOKEN written to $ENV_FILE"
        if [ -n "$FJ_REPLACED" ]; then
          log "  the token it replaces (scopes: all) stays valid: once abi has"
          log "  restarted, delete it in Forgejo (the admin's applications, nexus-*)"
        fi
        ;;
    esac
  fi
  # Nexus Code creates repos under owner CODING_FORGEJO_ORG (default abi) and
  # probes GET /users/<org>. Without this org, GetUserByName(abi) 404s and the
  # Code UI shows no repositories.
  FJ_TOK="$(grep -E '^FORGEJO_ADMIN_TOKEN=.+' "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-)"
  # FORGEJO_ADMIN_PASSWORD, as the admin token (the body on curl's stdin),
  # until Forgejo took it once: an admin made with a random password, by an
  # older bootstrap, or by a run Forgejo did not answer gets it at the next
  # start. Later starts leave it, so a password changed in Forgejo stays.
  if ! env_has FORGEJO_ADMIN_PASSWORD_SET; then
    if [ -n "$FJ_TOK" ] && printf '{"login_name":"%s","source_id":0,"password":"%s","must_change_password":false}' \
         "$FORGEJO_ADMIN_USERNAME" "$FORGEJO_ADMIN_PASSWORD" \
       | curl_auth_body "Authorization: token $FJ_TOK" -fsS -X PATCH \
           -H 'Content-Type: application/json' \
           "$FORGEJO_URL/api/v1/admin/users/$FORGEJO_ADMIN_USERNAME" >/dev/null 2>&1; then
      replace_env FORGEJO_ADMIN_PASSWORD_SET 1
      log "FORGEJO_ADMIN_PASSWORD set for $FORGEJO_ADMIN_USERNAME"
    else
      log "WARN: FORGEJO_ADMIN_PASSWORD not set yet for $FORGEJO_ADMIN_USERNAME:"
      log "  the next start tries again"
    fi
  fi
  if [ -n "$FJ_TOK" ]; then
    if curl_auth "Authorization: token $FJ_TOK" -fsS \
         "$FORGEJO_URL/api/v1/users/$FORGEJO_ORG" >/dev/null 2>&1; then
      log "Forgejo org/user $FORGEJO_ORG already exists"
    else
      log "creating Forgejo organization $FORGEJO_ORG"
      curl_auth "Authorization: token $FJ_TOK" -fsS -X POST "$FORGEJO_URL/api/v1/orgs" \
        -H "Content-Type: application/json" \
        -d "$(printf '{"username":"%s","visibility":"private"}' "$FORGEJO_ORG")" \
        >/dev/null 2>&1 \
        || log "WARN: could not create Forgejo org $FORGEJO_ORG"
    fi
    if ! curl_auth "Authorization: token $FJ_TOK" -fsS \
         "$FORGEJO_URL/api/v1/repos/$FORGEJO_ORG/monorepo" >/dev/null 2>&1; then
      log "creating $FORGEJO_ORG/monorepo"
      curl_auth "Authorization: token $FJ_TOK" -fsS -X POST \
        "$FORGEJO_URL/api/v1/admin/users/$FORGEJO_ORG/repos" -H "Content-Type: application/json" \
        -d '{"name":"monorepo","private":true,"auto_init":true}' \
        >/dev/null 2>&1 \
        || log "WARN: could not create $FORGEJO_ORG/monorepo"
    else
      log "$FORGEJO_ORG/monorepo already exists"
    fi
  else
    log "WARN: no FORGEJO_ADMIN_TOKEN : skipping org/repo seed"
  fi
  log "registering Actions runner..."
  # The organization's runner: it never takes jobs of other owners' repositories.
  printf '%s' "$FORGEJO_RUNNER_REGISTRATION_TOKEN" \
    | fj_in forgejo forgejo-cli actions register --secret-stdin --scope "$FORGEJO_ORG" >/dev/null 2>&1 \
    || log "WARN: runner registration for $FORGEJO_ORG failed: CI does not run until the next start"
fi

# ----------------------------------------------------------- Coder templates
CODER_CID="$(stack_container coder)"
TEMPLATE_DIR="/host/.abi/.deploy/docker/coder_prototype/template"
CODER_TOK="$(grep -E '^CODER_ADMIN_TOKEN=.+' "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-)"
if [ -z "$CODER_CID" ] || [ -z "$CODER_TOK" ]; then
  log "WARN: coder or CODER_ADMIN_TOKEN missing : skipping template push"
elif [ ! -f "$TEMPLATE_DIR/main.tf" ]; then
  # Local `abi deploy --coding` / ABI checkout: templates live under .deploy/docker.
  TEMPLATE_DIR="/host/.deploy/docker/coder_prototype/template"
  if [ ! -f "$TEMPLATE_DIR/main.tf" ]; then
    log "WARN: coder template main.tf missing : skipping template push"
    TEMPLATE_DIR=""
  fi
fi
if [ -n "${TEMPLATE_DIR:-}" ] && [ -f "$TEMPLATE_DIR/main.tf" ] && [ -n "$CODER_CID" ] && [ -n "$CODER_TOK" ]; then
  TPL_COUNT="$(curl_auth "Coder-Session-Token: $CODER_TOK" -fsS \
    "$CODER_URL/api/v2/templates" 2>/dev/null | jq 'length' 2>/dev/null || echo 0)"
  # The template's content, hashed: a changed template (its network, its
  # editor's address, ...) is pushed as a new version of abi-code-server.
  TPL_HASH="$(cd "$TEMPLATE_DIR" && find . -type f | sort | xargs sha256sum | sha256sum | cut -d' ' -f1)"
  TPL_PUSHED="$(grep -E '^CODER_TEMPLATE_SHA256=' "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-)"
  if [ "${TPL_COUNT:-0}" != "0" ] && [ "$TPL_PUSHED" = "$TPL_HASH" ]; then
    log "Coder template abi-code-server is current : skipping push"
  else
    if [ "${TPL_COUNT:-0}" != "0" ]; then
      log "pushing a new version of Coder template abi-code-server..."
      log "  existing workspaces keep the template they were built from:"
      log "  delete and recreate them to move them to the new one"
    else
      log "pushing Coder template abi-code-server..."
    fi
    docker exec "$CODER_CID" rm -rf /tmp/template >/dev/null 2>&1 || true
    if docker cp "$TEMPLATE_DIR" "$CODER_CID:/tmp/template" >/dev/null 2>&1 \
      && CODER_SESSION_TOKEN="$CODER_TOK" docker exec -e CODER_SESSION_TOKEN "$CODER_CID" \
           coder templates push abi-code-server -d /tmp/template --yes \
           --url http://127.0.0.1:7080 >/dev/null 2>&1; then
      log "Coder template abi-code-server pushed"
      replace_env CODER_TEMPLATE_SHA256 "$TPL_HASH"
    else
      log "WARN: Coder template push failed"
    fi
  fi
fi

if [ "${CODING_INIT_STRICT:-0}" = "1" ]; then
  _missing=""
  env_has CODER_ADMIN_TOKEN || _missing="$_missing CODER_ADMIN_TOKEN"
  env_has FORGEJO_ADMIN_TOKEN || _missing="$_missing FORGEJO_ADMIN_TOKEN"
  env_has FORGEJO_ADMIN_PASSWORD_SET || _missing="$_missing FORGEJO_ADMIN_PASSWORD"
  if [ -n "$_missing" ]; then
    log "ERROR: not done:$_missing (see the warnings above). Redeploy to retry."
    exit 1
  fi
fi

log "done."
exit 0
