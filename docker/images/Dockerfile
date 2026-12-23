FROM python:3.11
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

RUN pip install uv

# Headless Chromium for the Slides render check (#2205): Playwright's headless shell,
# the build the locked playwright drives (keep PLAYWRIGHT_VERSION equal to uv.lock's,
# tests/unit/test_slides_chromium_image.py checks it), and its system libraries. The
# venv's playwright finds it in PLAYWRIGHT_BROWSERS_PATH.
ARG PLAYWRIGHT_VERSION=1.66.0
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN pip install --no-cache-dir "playwright==${PLAYWRIGHT_VERSION}" \
    && playwright install --with-deps --only-shell chromium \
    && pip uninstall -y playwright \
    && rm -rf /var/lib/apt/lists/*

# Chromium never runs as root (#2201): the API does, so Playwright starts the browser
# through slides-chromium, which drops to the system user chromium (no home, no
# login) and runs the headless shell, linked as /usr/local/bin/chrome-headless-shell.
# Chromium sandboxes itself with user namespaces, which the container must allow
# (Docker's default seccomp profile does not; docs/adr/20261223_nexus_slides_render_check.md, D3).
COPY libs/naas-abi/naas_abi/apps/nexus/slides/slides-chromium /usr/local/bin/slides-chromium
RUN useradd --system --user-group --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin chromium \
    && shell="$(find /ms-playwright -type f -name chrome-headless-shell -perm -u+x)" \
    && test "$(echo "$shell" | wc -l)" = 1 && test -x "$shell" \
    && ln -s "$shell" /usr/local/bin/chrome-headless-shell \
    && chmod 0755 /usr/local/bin/slides-chromium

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
