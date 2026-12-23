FROM python:3.12

WORKDIR /app

COPY . .

# Install CA certificates
RUN apt-get update && apt-get install -y ca-certificates && update-ca-certificates

RUN pip install uv

# Install OpenCode CLI (required by OpencodeAgent)
RUN curl -fsSL https://opencode.ai/install | bash

RUN uv sync --no-dev

# Headless Chromium for the Nexus Slides render check, which every Slides create and
# save goes through (without it they answer 503): Playwright's headless shell and its
# system libraries, installed by the project's own playwright (uv.lock), the build it
# drives. The venv's playwright finds it in PLAYWRIGHT_BROWSERS_PATH.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN uv run --no-dev playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

# Chromium never runs as root: the API does, so it starts the browser through
# slides-chromium (the naas-abi package's), which drops to the system user chromium
# (no home, no login) and runs the headless shell, linked as
# /usr/local/bin/chrome-headless-shell. Chromium sandboxes itself with user
# namespaces where the container allows them; Docker's default seccomp profile does
# not, and it then runs as chromium without its sandbox, logged. The compose files
# run the API with chromium-seccomp.json, which allows them (#2281).
RUN useradd --system --user-group --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin chromium \
    && shell="$(find /ms-playwright -type f \( -name chrome-headless-shell -o -name headless_shell \) -perm -u+x)" \
    && if [ -z "$shell" ] || [ "$(echo "$shell" | wc -l)" != 1 ]; then \
        echo "expected one headless shell (chrome-headless-shell or headless_shell) in /ms-playwright, found: ${shell:-none}" >&2; \
        exit 1; \
    fi \
    && ln -s "$shell" /usr/local/bin/chrome-headless-shell \
    && naas_abi="$(uv run --no-dev python -c 'import importlib.util; print(importlib.util.find_spec("naas_abi").submodule_search_locations[0])')" \
    && install -m 0755 "$naas_abi/apps/nexus/slides/slides-chromium" /usr/local/bin/slides-chromium

CMD ["uv", "run", "python", "-m", "naas_abi_core.apps.api.api"]
