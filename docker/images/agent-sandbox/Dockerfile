# The agent image of ABI's OpenShell sandboxes (coding_environment, adapter
# `openshell`, and the sandboxes of `abi-node` on enrolled machines). It holds
# the agent CLIs and their Agent Client Protocol (ACP) adapters, at exact
# versions, for linux/amd64 and linux/arm64 (Apple silicon under Docker
# Desktop). A sandbox starts it by digest only: publish it with
# .github/workflows/build_agent_sandbox_image.yml and put the digest it prints
# (one multi-arch index) in the adapter's `templates` or in an agent program's
# `image` (services.agent_session.programs).
#
# The versions are in package.json, and package-lock.json holds the sha512 of
# every package, the native binaries of both architectures included: `npm ci`
# refuses a download that does not match. To move a version, change
# package.json, then run `npm install --package-lock-only --ignore-scripts`
# in this folder and commit both files. No install script runs: the two that
# the packages ship (claude-code, opencode-ai) only copy the native binary,
# which this file does itself.
#
# OpenShell gives a credential to a process only when the kernel path of the
# process (/proc/<pid>/exe) is a binary that the provider profile names. So
# the real binaries are files (not links) at /usr/local/bin/claude,
# /usr/local/bin/codex and /usr/local/bin/opencode, the paths of ABI's
# provider profiles (libs/naas-abi-sdk/naas_abi_sdk/openshell/profiles/). The
# npm packages keep links to them.
#
# The image's ENV does not reach the processes that ABI starts in a sandbox:
# the adapter sets their environment (TMPDIR, DISABLE_AUTOUPDATER, the
# executable paths). The ENV below is for a process that the image starts
# itself.
FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb

# Set by BuildKit for each platform of the build: amd64 or arm64.
ARG TARGETARCH

COPY package.json package-lock.json /usr/local/lib/abi-agents/

RUN set -eux; \
    case "$TARGETARCH" in \
        amd64) NPM_ARCH=x64; TRIPLE=x86_64-unknown-linux-musl ;; \
        arm64) NPM_ARCH=arm64; TRIPLE=aarch64-unknown-linux-musl ;; \
        *) echo "Unsupported TARGETARCH: '$TARGETARCH' (amd64 or arm64)" >&2; exit 1 ;; \
    esac; \
    apt-get update -qq; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
        git curl ca-certificates procps python3 ripgrep; \
    cd /usr/local/lib/abi-agents; \
    npm ci --omit=dev --ignore-scripts --no-fund --no-audit; \
    M=/usr/local/lib/abi-agents/node_modules; \
    # The ACP adapters, on PATH.
    ln -s "$M/.bin/claude-agent-acp" /usr/local/bin/claude-agent-acp; \
    ln -s "$M/.bin/codex-acp" /usr/local/bin/codex-acp; \
    # Claude Code: the native binary at /usr/local/bin/claude. The ACP adapter
    # runs it through CLAUDE_CODE_EXECUTABLE, not the Agent SDK's own copy.
    mv "$M/@anthropic-ai/claude-code-linux-$NPM_ARCH/claude" /usr/local/bin/claude; \
    rm -rf "$M/@anthropic-ai/claude-code" "$M"/@anthropic-ai/claude-code-linux-*; \
    rm -f "$M"/@anthropic-ai/claude-agent-sdk-linux-*/claude; \
    # Codex: the binary of the platform package, moved to /usr/local/bin/codex.
    # It finds its resources next to its own folder: links in /usr/local.
    V="$M/@openai/codex-linux-$NPM_ARCH/vendor/$TRIPLE"; \
    test -f "$V/bin/codex"; \
    mv "$V/bin/codex" /usr/local/bin/codex; \
    ln -s /usr/local/bin/codex "$V/bin/codex"; \
    ln -s "$V/bin/codex-code-mode-host" /usr/local/bin/codex-code-mode-host; \
    ln -s "$V/codex-resources" /usr/local/codex-resources; \
    ln -s "$V/codex-path" /usr/local/codex-path; \
    ln -s "$V/codex-package.json" /usr/local/codex-package.json; \
    # OpenCode: the binary of the platform package at /usr/local/bin/opencode.
    mv "$M/opencode-linux-$NPM_ARCH/bin/opencode" /usr/local/bin/opencode; \
    rm -rf "$M"/opencode-linux-*; \
    rm -f "$M/opencode-ai/bin/opencode.exe"; \
    ln -s /usr/local/bin/opencode "$M/opencode-ai/bin/opencode.exe"; \
    # Check: three files, not links, each one built for this platform, and each
    # one runs. The workflow runs the same --version checks on each platform.
    for b in claude codex opencode; do \
        test -f "/usr/local/bin/$b" && test ! -L "/usr/local/bin/$b"; \
    done; \
    /usr/local/bin/claude --version; \
    /usr/local/bin/codex --version; \
    /usr/local/bin/opencode --version; \
    npm cache clean --force; \
    rm -rf /var/lib/apt/lists/* /root/.npm /root/.cache; \
    mkdir -p /sandbox; \
    chown 1000:1000 /sandbox

ENV CLAUDE_CODE_EXECUTABLE=/usr/local/bin/claude \
    CODEX_PATH=/usr/local/bin/codex \
    DISABLE_AUTOUPDATER=1 \
    TMPDIR=/tmp

# The `node` user of the base image is uid 1000.
USER 1000
WORKDIR /sandbox
CMD ["sleep", "infinity"]
