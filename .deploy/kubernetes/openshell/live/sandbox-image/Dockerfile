# A small sandbox image for the live test: the base and the system packages of
# ABI's agent image (docker/images/agent-sandbox), without the agent CLIs.
# The test pushes it to the cluster's local registry and uses it by digest.
FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb
RUN set -eux; \
    apt-get update -qq; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
        git curl ca-certificates procps python3; \
    rm -rf /var/lib/apt/lists/*; \
    mkdir -p /sandbox; \
    chown 1000:1000 /sandbox
ENV TMPDIR=/tmp
USER 1000
WORKDIR /sandbox
CMD ["sleep", "infinity"]
