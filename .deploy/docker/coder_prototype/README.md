# Coder workspace templates

The Terraform templates Coder provisions coding workspaces from. The coding
stack (`abi deploy local --coding`, `abi deploy dokploy --coding`) pushes them:
its `coding-init` one-shot (`bootstrap-coding.sh`) reads `template/` from the
project's `.abi/.deploy/docker/coder_prototype/` (or `.deploy/docker/` in this
repository) and pushes it again whenever its content changes.

| Path | What |
|---|---|
| `template/main.tf` | `abi-code-server`: a Docker workspace running code-server behind the Coder agent, and the exec sidecar Nexus calls |
| `slides_template/main.tf` | `abi-slides`: the same workspace for Nexus Slides |
| `*/abi_sidecar.py` | The workspace's exec sidecar (bearer secret from the `sidecar_secret` parameter) |

coderd creates the workspace containers through `coder-docker`, the stack's
Docker API guard: a workspace runs unprivileged, with no host path, device or
host namespace, whatever a template asks, and on a network of its own that only
coderd, Forgejo and the API join (the template names the coding network; the
guard moves it). It answers by its container name only: the template sets no
hostname (Docker's is the short id). What the templates keep (editor on
loopback, system trust store, fixed network, no hostname) is tested in
`libs/naas-abi-cli/naas_abi_cli/cli/deploy/coding_stack_test.py`; the isolation
in `docker_guard_isolation_test.py` and `docker_guard_isolation_e2e_test.py`.

The earlier stand-alone embedding harness (its own Compose stack, Caddy edge
and scripts) is gone: it ran Coder as root with the host's Docker socket on
every interface.
