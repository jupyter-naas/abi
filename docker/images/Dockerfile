# The engine's tools, built from the repository (`docker build -f
# docker/images/Dockerfile .`): no code. Every input is pinned: the images by
# version and digest (Dependabot updates them), the AWS CLI and OpenCode by
# version and sha256.
FROM ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d AS uv

FROM python:3.11.18@sha256:1829edfddfa93b381f575e89221003055b9a0b6cf03dfe786edd798bb6817e83
WORKDIR /app

# Install CA certificates and LibreOffice (headless) for office-document
# preview conversion (docx/xlsx/pptx -> PDF) used by the Nexus files API.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        libreoffice-core \
        libreoffice-writer \
        libreoffice-calc \
        libreoffice-impress \
        fonts-dejavu \
        fonts-liberation \
        libgl1 \
        libglib2.0-0 \
    && update-ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /uvx /usr/local/bin/

# Add build argument for architecture
ARG TARGETARCH

# AWS CLI v2, one release, checked against its sha256. The hashes are those of
# the files the AWS CLI team signed (key FB5D B77F D5C1 18B8 0511 ADA8 A631 0ACC
# 4672 475C), checked with gpg when the release was chosen: a gpg check here
# would fail once the key's published expiry passes.
ARG AWS_CLI_VERSION=2.42.0
ARG AWS_CLI_SHA256_AMD64=aadc6bdaf7ec3af4660f0699daa23986434dd615c7fa9149ec7de237a37e8572
ARG AWS_CLI_SHA256_ARM64=ec914b286c4cad7e6e7d81b5b4190ef435482a7cccc5013747b1285a993f3c37
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
        amd64) arch=x86_64; sum="$AWS_CLI_SHA256_AMD64" ;; \
        arm64) arch=aarch64; sum="$AWS_CLI_SHA256_ARM64" ;; \
        *) echo "no AWS CLI for $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    cd /tmp; \
    curl -fsSL -o awscliv2.zip "https://awscli.amazonaws.com/awscli-exe-linux-${arch}-${AWS_CLI_VERSION}.zip"; \
    echo "${sum}  awscliv2.zip" | sha256sum -c -; \
    unzip -q awscliv2.zip; \
    ./aws/install; \
    rm -rf aws awscliv2.zip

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
