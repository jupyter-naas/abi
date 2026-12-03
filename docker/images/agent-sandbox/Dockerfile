# The agent image of ABI's OpenShell sandboxes (coding_environment, adapter
# `openshell`). It holds the agent CLIs and their Agent Client Protocol (ACP)
# adapters, at exact versions. A sandbox starts it by digest only: publish it
# with .github/workflows/build_agent_sandbox_image.yml and put the digest it
# prints in the adapter's `templates`.
#
# OpenShell gives a credential to a process only when the kernel path of the
# process (/proc/<pid>/exe) is a binary that the provider profile names. So
# the real binaries are files (not links) at /usr/local/bin/claude,
# /usr/local/bin/codex and /usr/local/bin/opencode, the paths of ABI's
# provider profiles (naas_abi_core/services/coding_environment/adapters/
# secondary/openshell_profiles/). The npm packages keep links to them.
#
# The image's ENV does not reach the processes that ABI starts in a sandbox:
# the adapter sets their environment (TMPDIR, DISABLE_AUTOUPDATER, the
# executable paths). The ENV below is for a process that the image starts
# itself.
FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb

ARG CLAUDE_CODE_VERSION=2.1.333
ARG CLAUDE_AGENT_ACP_VERSION=0.113.0
ARG CODEX_ACP_VERSION=2.12.1
ARG OPENCODE_VERSION=1.19.6

RUN set -eux; \
    apt-get update -qq; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
        git curl ca-certificates procps python3 ripgrep; \
    npm install -g --no-fund --no-audit \
        "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
        "@agentclientprotocol/claude-agent-acp@${CLAUDE_AGENT_ACP_VERSION}" \
        "@agentclientprotocol/codex-acp@${CODEX_ACP_VERSION}" \
        "opencode-ai@${OPENCODE_VERSION}"; \
    M=/usr/local/lib/node_modules; \
    # Claude Code: the native binary at /usr/local/bin/claude. The ACP adapter
    # runs it through CLAUDE_CODE_EXECUTABLE, not the Agent SDK's own copy.
    rm -f /usr/local/bin/claude /usr/local/bin/opencode; \
    cp "$M/@anthropic-ai/claude-code/bin/claude.exe" /usr/local/bin/claude; \
    chmod 0755 /usr/local/bin/claude; \
    rm -rf "$M/@anthropic-ai/claude-code"; \
    rm -f "$M/@agentclientprotocol/claude-agent-acp/node_modules/@anthropic-ai/claude-agent-sdk-linux-x64/claude"; \
    # Codex: the binary that codex-acp bundles, moved to /usr/local/bin/codex.
    CODEX=$(find "$M/@agentclientprotocol/codex-acp" -path '*x86_64-unknown-linux-musl/bin/codex' -type f | head -1); \
    test -n "$CODEX"; \
    V=$(dirname "$(dirname "$CODEX")"); \
    mv "$V/bin/codex" /usr/local/bin/codex; \
    ln -s /usr/local/bin/codex "$V/bin/codex"; \
    ln -s "$V/bin/codex-code-mode-host" /usr/local/bin/codex-code-mode-host; \
    ln -s "$V/codex-resources" /usr/local/codex-resources; \
    ln -s "$V/codex-path" /usr/local/codex-path; \
    ln -s "$V/codex-package.json" /usr/local/codex-package.json; \
    # OpenCode: the linux-x64 binary at /usr/local/bin/opencode.
    mv "$M/opencode-ai/node_modules/opencode-linux-x64/bin/opencode" /usr/local/bin/opencode; \
    rm -rf "$M"/opencode-ai/node_modules/opencode-linux-x64-baseline* \
        "$M"/opencode-ai/node_modules/*musl* "$M/opencode-ai/bin/opencode.exe"; \
    ln -s /usr/local/bin/opencode "$M/opencode-ai/bin/opencode.exe"; \
    # Check: three files, not links, and each one runs.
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
