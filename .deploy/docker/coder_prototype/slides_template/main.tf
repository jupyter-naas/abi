# Slides runtime template (abi-slides): same Docker + sidecar stack as
# abi-code-server, provisioned invisibly for Nexus Slides. Business users never
# see Coder chrome; Nexus hosts Monaco + preview. Push as: abi-slides.
terraform {
  required_providers {
    coder  = { source = "coder/coder" }
    docker = { source = "kreuzwerker/docker" }
  }
}

provider "coder" {}
provider "docker" {}

data "coder_workspace" "me" {}
data "coder_workspace_owner" "me" {}

# Host architecture of the provisioner (== the docker host that runs the
# workspace container). The agent binary MUST match it: declaring amd64 on an
# arm64 host (e.g. Apple Silicon) runs the agent under Rosetta, where the
# tailnet's WireGuard handshake fails ("invalid initiation message") and app
# proxying times out. Deriving the arch keeps the template portable.
data "coder_provisioner" "me" {}

# Branch-per-workspace + agent-bridge parameters (Phase 1/2). In the bundled
# stack these are set by the coding_environment service when it provisions.
data "coder_parameter" "repo_url" {
  name         = "repo_url"
  display_name = "Repository (clone URL)"
  description  = "Forgejo clone URL, with no credential: git asks the credential helper for a short-lived token"
  default      = ""
  mutable      = true
}

data "coder_parameter" "branch" {
  name         = "branch"
  display_name = "Branch"
  description  = "Branch to check out — one workspace per branch"
  default      = "main"
  mutable      = true
}

data "coder_parameter" "abi_api_base" {
  name         = "abi_api_base"
  display_name = "ABI API base"
  description  = "Nexus API base; the OpenAI-compatible shim is at <base>/api/v1"
  default      = "http://abi:9879"
  mutable      = true
}

data "coder_parameter" "abi_token" {
  name         = "abi_token"
  display_name = "ABI token"
  description  = "Per-user token Continue uses to reach abi agents via the shim"
  default      = ""
  mutable      = true
}

data "coder_parameter" "abi_agents" {
  name         = "abi_agents"
  display_name = "ABI agents"
  description  = "Comma-separated abi agent ids to expose in Continue's model picker (first = default)"
  default      = "AbiAgent"
  mutable      = true
}

data "coder_parameter" "git_author_name" {
  name         = "git_author_name"
  display_name = "Git author name"
  default      = ""
  mutable      = true
}

data "coder_parameter" "git_author_email" {
  name         = "git_author_email"
  display_name = "Git author email"
  default      = ""
  mutable      = true
}

data "coder_parameter" "docker_network" {
  name         = "docker_network"
  display_name = "Docker network"
  description  = "The coding network the workspace joins to reach Forgejo, coderd and the API (set by the coding_environment service from its configuration)"
  default      = ""
  # Fixed when the workspace is created: an update cannot move it to another
  # network.
  mutable      = false
}

data "coder_parameter" "sidecar_secret" {
  name         = "sidecar_secret"
  display_name = "Sidecar secret"
  description  = "Bearer secret the abi server uses to call this workspace's exec sidecar (required; set by the coding_environment service). Empty values fail sidecar startup unless ABI_SIDECAR_INSECURE=1."
  # No empty default: an omitted secret must not silently disable auth.
  mutable      = true
}

data "coder_parameter" "dev_port" {
  name         = "dev_port"
  display_name = "Dev server port"
  description  = "Port the Preview app proxies to — run your dev server here (e.g. npm run dev) and open Preview"
  default      = "3000"
  mutable      = true
}

locals {
  # The exec sidecar that lets server-side abi agents act on ~/project. Shipped
  # in the template dir and base64-injected so any content is safe in the shell.
  sidecar_b64 = base64encode(file("${path.module}/abi_sidecar.py"))

  # Every value the startup script uses reaches it base64-encoded, inside single
  # quotes, and is decoded into a shell variable: a display name, a branch or a
  # URL is data, never script text, whatever it holds.
  git_author_name_b64  = base64encode(data.coder_parameter.git_author_name.value)
  git_author_email_b64 = base64encode(data.coder_parameter.git_author_email.value)
  repo_url_b64         = base64encode(data.coder_parameter.repo_url.value)
  branch_b64           = base64encode(data.coder_parameter.branch.value)
  sidecar_secret_b64   = base64encode(data.coder_parameter.sidecar_secret.value)

  # Build Continue's config.json from the agent list so the IDE model picker
  # lists every abi agent the gateway exposes (the first id is the default).
  abi_agent_ids = [
    for a in split(",", data.coder_parameter.abi_agents.value) : trimspace(a)
    if trimspace(a) != ""
  ]
  continue_config_b64 = base64encode(jsonencode({
    models = [
      for name in local.abi_agent_ids : {
        title    = "ABI (${name})"
        provider = "openai"
        model    = name
        apiBase  = "${data.coder_parameter.abi_api_base.value}/api/v1"
        apiKey   = data.coder_parameter.abi_token.value
      }
    ]
  }))

  # code-server user settings: make Continue the only AI assistant by turning off
  # VS Code's built-in Copilot/Chat (which otherwise shows the "Sign in to use
  # GitHub Copilot" panel), and quiet first-run prompts.
  code_server_settings_b64 = base64encode(jsonencode({
    "github.copilot.enable"                       = { "*" = false }
    "github.copilot.editor.enableAutoCompletions" = false
    "chat.commandCenter.enabled"                  = false
    "workbench.startupEditor"                     = "none"
    "security.workspace.trust.enabled"            = false
    "telemetry.telemetryLevel"                    = "off"
    # Disable VS Code's built-in Chat entirely (it otherwise registers a view
    # in the secondary/right side bar) so Continue is the only AI assistant.
    # This is a real settings key (disk-redirected by code-server), unlike view
    # LAYOUT which lives in per-browser IndexedDB and can't be seeded server-side.
    "chat.disableAIFeatures" = true
  }))
}

resource "coder_agent" "main" {
  arch = data.coder_provisioner.me.arch
  os   = "linux"
  # Platform data-services config, exported into EVERY shell the agent spawns —
  # interactive terminals and the agent's own non-interactive exec alike. (A
  # .bashrc export would be skipped by the default non-interactive early-return
  # guard, so the CLI wouldn't see it when an agent runs it.)
  env = {
    ABI_API_BASE = data.coder_parameter.abi_api_base.value
    ABI_TOKEN    = data.coder_parameter.abi_token.value
  }
  startup_script = <<-EOT
    set -e
    # 0) Workspace exec sidecar FIRST — Abi/Nexus probe :8378 as soon as the
    #    agent is up. Do not wait on code-server install (often minutes on cold boot).
    mkdir -p "$HOME/project"
    echo '${local.sidecar_b64}' | base64 -d > "$HOME/.abi_sidecar.py" || true
    SIDECAR_SECRET="$(echo '${local.sidecar_secret_b64}' | base64 -d)"
    ABI_SIDECAR_SECRET="$SIDECAR_SECRET" \
      ABI_SIDECAR_ROOT="$HOME/project" ABI_SIDECAR_PORT=8378 \
      nohup python3 "$HOME/.abi_sidecar.py" > /tmp/abi_sidecar.log 2>&1 &
    # 1) The editor.
    if ! command -v code-server >/dev/null 2>&1; then
      curl -fsSL https://code-server.dev/install.sh | sh
    fi
    # 2) Continue extension from Open VSX (the registry code-server uses) — the
    #    bridge to abi + generic agents. Pinned to the last 1.x: Continue 2.x is a
    #    Hub/sign-in rewrite that hides our injected ~/.continue/config.json models
    #    behind onboarding. 1.3.x reads the config.json `models` format natively and
    #    shows the sidebar + agents with no sign-in.
    code-server --install-extension Continue.continue@1.3.40 || true
    # 3) Point Continue at abi's OpenAI-compatible shim (Phase 2). The config is
    #    built server-side (one model entry per registered agent) so the model
    #    picker lists every agent the gateway exposes.
    mkdir -p "$HOME/.continue"
    echo '${local.continue_config_b64}' | base64 -d > "$HOME/.continue/config.json"
    # 4) Identify the committer so pushes are attributed to the user.
    GIT_AUTHOR_NAME_VALUE="$(echo '${local.git_author_name_b64}' | base64 -d)"
    GIT_AUTHOR_EMAIL_VALUE="$(echo '${local.git_author_email_b64}' | base64 -d)"
    if [ -n "$GIT_AUTHOR_NAME_VALUE" ]; then
      git config --global user.name "$GIT_AUTHOR_NAME_VALUE"
    fi
    if [ -n "$GIT_AUTHOR_EMAIL_VALUE" ]; then
      git config --global user.email "$GIT_AUTHOR_EMAIL_VALUE"
    fi
    # 4b) git credentials, for the platform's forge only: at each fetch and
    #     push to it, git asks Nexus for a short-lived token with this
    #     environment's own key ($ABI_TOKEN, from the agent's environment). No
    #     token is in the clone URL or in .git/config, and access ends when
    #     IAM's does. The helper is registered for the forge's URL, and checks
    #     the host git names: a clone of any other host (a URL of the person's,
    #     a submodule) never gets the token.
    REPO_URL="$(echo '${local.repo_url_b64}' | base64 -d)"
    BRANCH="$(echo '${local.branch_b64}' | base64 -d)"
    # A workspace of before may still get a clone URL with a token in it
    # (Coder keeps a parameter's last value): never used as it is.
    REPO_URL="$(printf '%s' "$REPO_URL" | sed -E 's#^(https?://)[^/@]*@#\1#')"
    # Only the helper an earlier start registered for every host: the person's
    # own helpers (a store for GitHub, ...) stay.
    git config --global --unset-all credential.helper '\.abi-git-credential' 2>/dev/null || true
    FORGE_BASE="$(printf '%s' "$REPO_URL" | sed -nE 's#^(https?://[^/]+)/.*#\1#p')"
    if [ -n "$FORGE_BASE" ]; then
      FORGE_HOST="$(printf '%s' "$FORGE_BASE" | sed -E 's#^https?://##')"
      cat > "$HOME/.abi-git-credential" <<'HELPER'
    #!/bin/sh
    # git credential helper of this workspace: a short-lived token from Nexus,
    # for the platform's forge ($1, its host) and no other host.
    [ "$2" = get ] || exit 0
    HOST="$(sed -n 's/^host=//p')"
    [ -n "$1" ] && [ "$HOST" = "$1" ] || exit 0
    exec curl -fsS -X POST -H "Authorization: Bearer $ABI_TOKEN" \
      "$ABI_API_BASE/api/coding-environments/git-credential"
    HELPER
      chmod 0700 "$HOME/.abi-git-credential"
      # git's own cache answers first, for an hour (less than a token's life):
      # one token for many fetches and pushes, not one each. A token refused
      # (access ended) is erased from it, and git asks Nexus again.
      git config --global --unset-all "credential.$FORGE_BASE.helper" 2>/dev/null || true
      git config --global --add "credential.$FORGE_BASE.helper" "cache --timeout=3600"
      git config --global --add "credential.$FORGE_BASE.helper" "$HOME/.abi-git-credential $FORGE_HOST"
    fi
    # 5) Clone the monorepo on this workspace's branch (branch-per-workspace).
    #    Always ensure the folder exists so code-server has something to open
    #    even when no repo_url is supplied (otherwise it shows "Workspace does
    #    not exist"). git clone into an existing *empty* dir is fine. The branch
    #    is created server-side before provisioning, so we just check it out.
    #    ($HOME/project was created in step 0 for the sidecar jail.) A few
    #    tries: Nexus records the environment the helper names just after
    #    Coder takes the build. A checkout of before keeps its origin URL with
    #    a token in it, which git uses rather than asking the helper: it moves
    #    to the URL with no credential.
    if [ -n "$REPO_URL" ] && [ -d "$HOME/project/.git" ]; then
      ORIGIN="$(git -C "$HOME/project" remote get-url origin 2>/dev/null || true)"
      case "$ORIGIN" in
        http://*@* | https://*@*) git -C "$HOME/project" remote set-url origin "$REPO_URL" || true ;;
      esac
    elif [ -n "$REPO_URL" ]; then
      for _ in $(seq 1 20); do
        git clone -- "$REPO_URL" "$HOME/project" && break
        sleep 3
      done
      (cd "$HOME/project" \
        && (git checkout "$BRANCH" -- 2>/dev/null || git checkout -b "$BRANCH")) || true
    fi
    # 5b) code-server user settings (written before serving so they load fresh):
    #     disable VS Code's built-in Copilot/Chat so Continue is the AI assistant.
    mkdir -p "$HOME/.config/Code/User" "$HOME/.local/share/code-server/User"
    echo '${local.code_server_settings_b64}' | base64 -d > "$HOME/.config/Code/User/settings.json"
    cp "$HOME/.config/Code/User/settings.json" \
      "$HOME/.local/share/code-server/User/settings.json" 2>/dev/null || true
    # NOTE: view LAYOUT (which side bar a view sits in) is NOT seedable from a
    # file here — code-server's web build keeps it in per-browser IndexedDB, not
    # state.vscdb. So we don't try to relocate Continue server-side; the built-in
    # Chat is removed via the setting above, and Continue can be dragged to the
    # right (persists per browser).
    # 5c) Install the abi-platform CLI (the workspace client for platform data
    #     services — object storage, etc.). It's a single self-contained script
    #     served by the API (no package index, and the abi source isn't cloned
    #     here); only needs click + httpx. Ubuntu 24.04's system pip is
    #     externally-managed (PEP 668), so --break-system-packages. The binary
    #     goes to /usr/local/bin (always on PATH, for the agent's exec too);
    #     falls back to ~/.local/bin if sudo is unavailable. Its config
    #     (ABI_API_BASE / ABI_TOKEN) comes from the agent env, set above.
    python3 -m pip install --user --break-system-packages --quiet click httpx >/dev/null 2>&1 || true
    if curl -fsS -H "Authorization: Bearer $ABI_TOKEN" \
        "$ABI_API_BASE/api/platform/cli" -o /tmp/abi-platform 2>/dev/null; then
      chmod +x /tmp/abi-platform
      sudo install -m 0755 /tmp/abi-platform /usr/local/bin/abi-platform 2>/dev/null \
        || { mkdir -p "$HOME/.local/bin"; cp /tmp/abi-platform "$HOME/.local/bin/abi-platform"; }
    fi
    # 6) Serve the editor on the project, then wait until it is actually up and
    #    warm the workbench once so the extension host loads Continue BEFORE the
    #    user first connects. Without this, code-server reports healthy as soon as
    #    the port is open — but the extension host is still starting, so the first
    #    session renders without the Continue sidebar until a manual reload.
    #    It listens on the container's loopback only: the Coder agent proxies
    #    it to the owner, after Coder's own sign-in.
    code-server --auth none --port 13337 --host 127.0.0.1 "$HOME/project" \
      >/tmp/code-server.log 2>&1 &
    for _ in $(seq 1 60); do
      curl -fsS http://localhost:13337/healthz >/dev/null 2>&1 && break
      sleep 1
    done
    # Prime the workbench so the extension host activates extensions now.
    curl -fsS http://localhost:13337/ >/dev/null 2>&1 || true
    sleep 3
  EOT
}

resource "coder_app" "code-server" {
  agent_id     = coder_agent.main.id
  slug         = "code-server"
  display_name = "code-server"
  url          = "http://localhost:13337/"
  icon         = "/icon/code.svg"
  # subdomain app => first-party cookie story works under *.coder.<domain>.
  subdomain = true
  # owner share => the authoritative auth test (a public app needs no cookie).
  share = "owner"
  healthcheck {
    url       = "http://localhost:13337/healthz"
    interval  = 5
    threshold = 6
  }
}

# Preview app: proxies to the user's dev server (run e.g. `npm run dev` on
# dev_port). No healthcheck — the port is down until the user starts a server,
# and a healthcheck would keep the app perpetually "unhealthy" and unproxied.
resource "coder_app" "dev" {
  agent_id     = coder_agent.main.id
  slug         = "dev"
  display_name = "Preview"
  url          = "http://localhost:${data.coder_parameter.dev_port.value}/"
  icon         = "/icon/widgets.svg"
  subdomain    = true
  share        = "owner"
}

resource "docker_image" "main" {
  name = "codercom/enterprise-base:ubuntu"
  # The base image is shared across all workspaces. Without this, destroying one
  # workspace tries to remove the image and fails ("image is in use by another
  # container"), which leaves the whole delete build failed and the workspace
  # stuck — blocking its name. keep_locally leaves the image on the host.
  keep_locally = true
}

# The API calls the workspace's exec sidecar by this name. The stack's Docker
# guard refuses a hostname or network alias that names anything else, so no
# workspace answers for another's. The container sets no hostname: Docker's is
# its short id (a hostname has 64 bytes at most, this name up to 71).
locals {
  container_name = "coder-${data.coder_workspace_owner.me.name}-${lower(data.coder_workspace.me.name)}"
}

resource "docker_container" "workspace" {
  count    = data.coder_workspace.me.start_count
  image    = docker_image.main.name
  name     = local.container_name
  entrypoint = ["sh", "-c", coder_agent.main.init_script]
  env = ["CODER_AGENT_TOKEN=${coder_agent.main.token}"]
  # No raw sockets (no ARP or forged packets on the shared coding network).
  # The stack's Docker guard drops NET_RAW whatever the template says:
  # declared here, spelled as Docker reports it, so Terraform's plan matches
  # the container it reads back.
  capabilities {
    drop = ["CAP_NET_RAW"]
  }
  # Attach to the coding network (when set). The stack's Docker guard puts the
  # workspace on a network of its own instead, which Forgejo (git clone/push),
  # coderd and the API join under their service names: no other workspace and
  # none of the stack's data services. Terraform does not read this block
  # back, so the move plans no change. The workspace trusts the system's CA
  # store only.
  dynamic "networks_advanced" {
    for_each = data.coder_parameter.docker_network.value == "" ? [] : [data.coder_parameter.docker_network.value]
    content {
      name = networks_advanced.value
    }
  }
}
