FROM python:3.11
WORKDIR /app

# Install CA certificates and the runtime libs required by opencv (libGL, libglib),
# which is pulled in transitively by docling for PDF conversion pipelines.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        libgl1 \
        libglib2.0-0 \
    && update-ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# LibreOffice (headless) for the Nexus Files office previews (docx/xlsx/pptx -> PDF)
# and the Slides PPTX parity gate, with the faces the gate measures the PPTX against:
# Liberation (metric-compatible with Arial and Times New Roman) and DejaVu. Each
# conversion runs soffice with a profile, a home and a temporary folder of its own,
# so the user that runs the API needs no LibreOffice home. The same block in
# .deploy/docker/images/Dockerfile and docker/images/Dockerfile.linux.x86_64
# (tests/unit/test_api_image_libreoffice.py).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-core \
        libreoffice-writer \
        libreoffice-calc \
        libreoffice-impress \
        fonts-dejavu \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/*

RUN pip install uv

# Add build argument for architecture
ARG TARGETARCH

# Install AWS CLI based on architecture
RUN if [ "$TARGETARCH" = "arm64" ]; then \
        curl "https://awscli.amazonaws.com/awscli-exe-linux-aarch64.zip" -o "awscliv2.zip"; \
    else \
        curl "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o "awscliv2.zip"; \
    fi \
    && unzip awscliv2.zip \
    && ./aws/install

# Install OpenCode CLI (required by OpencodeAgent)
RUN curl -fsSL https://opencode.ai/install | bash

# Headless Chromium for the Nexus Slides render check, which every Slides create and
# save goes through (without it they answer 503): Playwright's headless shell and its
# system libraries, installed by the playwright version uv.lock pins, the build the
# venv's playwright drives (the venv is synced from the mounted repository when the
# container starts). The venv's playwright finds it in PLAYWRIGHT_BROWSERS_PATH.
# Rebuild the image when the lock moves playwright.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN --mount=type=bind,source=uv.lock,target=/tmp/uv.lock \
    version="$(python -c 'import sys, tomllib; print(next((p["version"] for p in tomllib.load(open(sys.argv[1], "rb"))["package"] if p["name"] == "playwright"), ""))' /tmp/uv.lock)" \
    && if [ -z "$version" ]; then \
        echo "uv.lock pins no playwright: upgrade naas-abi (uv lock --upgrade-package naas-abi)" >&2; \
        exit 1; \
    fi \
    && pip install --no-cache-dir "playwright==${version}" \
    && playwright install --with-deps --only-shell chromium \
    && pip uninstall -y playwright \
    && rm -rf /var/lib/apt/lists/*

# Chromium never runs as root: the API does, so it starts the browser through
# slides-chromium (the naas-abi package's, the one copy), which drops to the system
# user chromium (no home, no login) and runs the headless shell, linked as
# /usr/local/bin/chrome-headless-shell. Chromium sandboxes itself with user
# namespaces where the container allows them; Docker's default seccomp profile does
# not, and it then runs as chromium without its sandbox, logged
# (docs/adr/20261223_nexus_slides_render_check.md, D3).
COPY libs/naas-abi/naas_abi/apps/nexus/slides/slides-chromium /usr/local/bin/slides-chromium
RUN useradd --system --user-group --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin chromium \
    && shell="$(find /ms-playwright -type f \( -name chrome-headless-shell -o -name headless_shell \) -perm -u+x)" \
    && if [ -z "$shell" ] || [ "$(echo "$shell" | wc -l)" != 1 ]; then \
        echo "expected one headless shell (chrome-headless-shell or headless_shell) in /ms-playwright, found: ${shell:-none}" >&2; \
        exit 1; \
    fi \
    && ln -s "$shell" /usr/local/bin/chrome-headless-shell \
    && chmod 0755 /usr/local/bin/slides-chromium
