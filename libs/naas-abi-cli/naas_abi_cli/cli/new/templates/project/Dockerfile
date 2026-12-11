# The project's engine image (`abi deploy naas`, `abi deploy dokploy`). Every
# input is pinned: the images by version and digest, OpenCode by version and
# sha256, the Python packages by uv.lock. The engine runs as `abi`, not root.
# .dockerignore keeps secrets and local state out of `COPY . .`.
FROM ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d AS uv

FROM python:3.12.16@sha256:9dd21fafb95870b99f9faa703a947d08feeb673048ad556e92ce503d0c086a95

# Install CA certificates
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && update-ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /uvx /usr/local/bin/

ARG TARGETARCH

# OpenCode CLI (required by OpencodeAgent), one release, checked against the
# sha256 GitHub records for its release files.
ARG OPENCODE_VERSION=1.19.6
ARG OPENCODE_SHA256_AMD64=47734e08968b30cc22a0bffb6d9feeed76ad4aa743213a12122040392d09a057
ARG OPENCODE_SHA256_ARM64=5b68c1f4c5e75b4134e664cc8f36d634d64208d4fcfe5bcf3b48bab699c2dbac
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
        amd64) arch=x64; sum="$OPENCODE_SHA256_AMD64" ;; \
        arm64) arch=arm64; sum="$OPENCODE_SHA256_ARM64" ;; \
        *) echo "no OpenCode for $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    cd /tmp; \
    curl -fsSL -o opencode.tar.gz "https://github.com/anomalyco/opencode/releases/download/v${OPENCODE_VERSION}/opencode-linux-${arch}.tar.gz"; \
    echo "${sum}  opencode.tar.gz" | sha256sum -c -; \
    tar -xzf opencode.tar.gz -C /usr/local/bin opencode; \
    chmod 755 /usr/local/bin/opencode; \
    rm opencode.tar.gz

# The engine's user. It owns the project folder (the engine writes storage/ and
# its .env there) and the folders the Dokploy stack mounts volumes on, so a new
# volume starts with its owner.
RUN useradd --create-home --uid 10001 --user-group abi \
    && install -d -o abi -g abi /app /var/lib/abi-secrets /var/cache/huggingface
ENV HOME=/home/abi \
    HF_HOME=/var/cache/huggingface

WORKDIR /app
COPY --chown=abi:abi . .
USER abi

RUN uv sync --locked --no-dev

CMD ["uv", "run", "--no-dev", "python", "-m", "naas_abi_core.apps.api.api"]
