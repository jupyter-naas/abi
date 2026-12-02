# The OpenShell sandbox gateway on Kubernetes

ABI runs agent sandboxes through an OpenShell gateway (the `openshell` adapter
of `coding_environment`). On a Kubernetes cluster, the gateway runs from
**OpenShell's own Helm chart**, with the values in this folder. ABI ships no
chart or manifests of its own.

| File | What it is |
|---|---|
| `values.yaml` | ABI's values for OpenShell's chart **0.1.10** |
| `gateway-pki.sh` | The gateway's PKI, and the operator certificate of ABI's engine |
| `check_rendered.py`, `render_check.sh` | The CI check of the rendered chart |
| `live/` | The live test on a short-lived k3d cluster (`live/k3d_live_test.sh`) |

## Prerequisites

- **Agent Sandbox** (kubernetes-sigs): its CRDs and controller
  (`agents.x-k8s.io`). The chart does not install them, and its preflight
  check stops the install when they are missing. Tested with v1.0.12:

  ```bash
  kubectl apply -f https://github.com/kubernetes-sigs/agent-sandbox/releases/download/v1.0.12/sandbox.yaml
  ```

- **A CNI that enforces NetworkPolicy** (Calico, Cilium, or the policy
  controller of k3s, for example). If NetworkPolicy is not enforced, a sandbox
  can get around the supervisor's network policy.
- **A Kata RuntimeClass**, made by kata-deploy (`kata-qemu`, `kata-clh`,
  `kata-fc`) or by the cloud (`kata-vm-isolation` on AKS Pod Sandboxing).
  Kata needs KVM or nested virtualization on the nodes. Set its name in
  `server.defaultRuntimeClassName` (default `kata-qemu`). The gateway admits
  a RuntimeClass only when it has the label
  `openshell.ai/sandbox-attachable: "true"`:

  ```bash
  kubectl label runtimeclass kata-qemu openshell.ai/sandbox-attachable=true
  ```

  Only the sandbox's workload pod gets the runtime class. Its supervisor (the
  proxy that applies the policy) runs in a separate pod with the cluster's
  default runtime.
- **Block storage** for the gateway's SQLite database (a ReadWriteOnce
  volume). Never NFS or another network filesystem.
- **Helm 3.14 or later.** The CI check uses Helm 3.22.1.

## Install

1. Make the gateway's PKI and its Secrets, **before** the chart
   ("Engine identity", below):

   ```bash
   ./gateway-pki.sh issue ./pki --namespace openshell --san <address the engine connects to>
   kubectl create namespace openshell
   ./gateway-pki.sh secrets ./pki --namespace openshell
   ```

2. Write your own values file, for example `my-values.yaml`: the issuer, the
   storage and the Service. Do not change `values.yaml`.

   ```yaml
   server:
     oidc:
       issuer: "https://nexus.example.com/idp"
       audience: "https://nexus.example.com/idp"
     dataStorageClass: <a block-backed StorageClass>
   service:
     type: LoadBalancer
   ```

3. Install the chart at the pinned version:

   ```bash
   helm install openshell oci://quay.io/ai-openshell/charts/openshell \
     --version 0.1.10 -n openshell -f values.yaml -f my-values.yaml
   ```

   The chart's OCI digest at 0.1.10 is
   `sha256:b6f9327acd42c9f4628628c76c33b4264b5b7445c34eaaf57b9256b5e0c1fa5f`
   (`helm pull` prints it).

## The settings, and why

| Setting | Value | Why |
|---|---|---|
| `gateway.image.digest`, `supervisor.image.digest`, `sandboxRuntime.image.digest`, `sandbox.image.digest` | OpenShell 0.1.10 digests | Every image is pinned. An upgrade is a change that you test. |
| `server.telemetryEnabled` | `false` | No anonymous telemetry, from the gateway or from the supervisors (the gateway gives its value to each supervisor). |
| `server.defaultRuntimeClassName` | `kata-qemu` | Each sandbox runs in a Kata VM. ABI's engine names no runtime class, so this default applies. |
| `server.drivers.kubernetes.workspaceMode` | `managed` | The driver makes one namespace for each OpenShell workspace, with its NetworkPolicies. ABI makes one OpenShell workspace for each ABI workspace. |
| `networkPolicy.enabled` | `true` | Sandbox pods accept SSH from the gateway only; in managed mode each workspace namespace gets the policy. |
| `replicaCount`, `workload.kind` | `1`, `statefulset` | One gateway on SQLite. More replicas need PostgreSQL (`server.externalDbSecret`). |
| `server.tls.enableMtls` | `true` | The gateway asks for a client certificate: the engine's operator identity. |
| `gatewayConfig."openshell.gateway.mtls_auth"` | `enabled: false`, `operator_enabled: true` | Only a certificate with `OU=operator` is an identity. The sandboxes and the gateway's own peers present certificates too, and must not be users. |
| `server.oidc` | ABI's issuer, `audience` = issuer, `rolesClaim: groups`, two roles | Single sign-on for people (below). |
| `server.otlp.endpoint` | empty | ABI's receiver for the gateway's OCSF records comes later. |
| `server.auth.allowUnauthenticatedUsers`, `server.enableWebsocketTunnel` | `false` | No access without an identity, and no tunnel behind a proxy. |
| `pkiInitJob.enabled` | `true` | The Job makes the sandbox JWT keys. It keeps the TLS Secrets of `gateway-pki.sh`. |

Other settings that you can need, in your own values file:
`server.dataStorageClass` and `server.dataStorageSize` (the database),
`server.workspaceStorageClass` (each sandbox's volume),
`server.sandboxImagePullSecrets` (sandbox images in a private registry; in
managed mode each workspace namespace must hold the Secret), and
`server.credentialStorage.existingSecret` (the key-encryption key, for an
install rendered with `helm template`).

## Engine identity: the operator certificate

ABI's engine connects to the gateway with **one mTLS client certificate whose
OU is `operator`**. With OIDC on, only an operator or the OIDC admin role can
make workspaces. The operator is an admin of every workspace, so the adapter
adds no workspace member for it.

OpenShell's pre-install Job makes TLS Secrets with a CA whose key it does not
keep: nobody can issue an operator certificate from that CA. Thus
`gateway-pki.sh` makes the PKI before the install, and you keep the CA key:

```bash
./gateway-pki.sh issue ./pki --namespace openshell --san gateway.example.com
```

It writes `pki/ca.{crt,key}`, `pki/server/` (the gateway's certificate, with
the Service's names and each `--san`), `pki/client/` (the chart's client
Secret) and `pki/operator/` (`OU=operator`, `CN=abi-engine`). Keys are EC
P-256 and every file is mode 0600. Run `issue` again with the same folder to
renew the certificates with the same CA, then `secrets` again; restart the
engine to read a new operator certificate.

Give the engine three secrets, by these names, in ABI's secret service:

| Secret | Value |
|---|---|
| `OPENSHELL_CA_CERT` | `pki/ca.crt` (verifies the gateway) |
| `OPENSHELL_CLIENT_CERT` | `pki/operator/tls.crt` |
| `OPENSHELL_CLIENT_KEY` | `pki/operator/tls.key` |

A value is PEM, or base64 of PEM for a one-line `.env`.
`./gateway-pki.sh dotenv ./pki <file>` writes the three lines into a dotenv
file of the secret service (mode 0600) and prints only the names.

**The operator key can read every credential granted to a sandbox**
(`GetProviderCredentials`). Keep it only in ABI's secret service, and keep the
CA key offline: anyone with the CA key can issue another operator
certificate. The gateway does not revoke one certificate: to remove an
operator, make a new CA and new certificates.

Then the engine's configuration:

```yaml
coding_environment_adapter:
  adapter: openshell
  config:
    gateway: "gateway.example.com:8080"
    server_name: "gateway.example.com"     # only when the address is not in the certificate
    ca_cert_secret: OPENSHELL_CA_CERT
    client_cert_secret: OPENSHELL_CLIENT_CERT
    client_key_secret: OPENSHELL_CLIENT_KEY
    templates:
      - id: agents
        image: "ghcr.io/jupyter-naas/abi/agent-sandbox@sha256:<digest>"
    egress:
      - host: pypi.org
        binaries: [/usr/bin/python3]
```

## Direct TLS only

The engine must reach the gateway over **direct TLS**: a LoadBalancer, a
NodePort, or TLS passthrough (an OpenShift Route with passthrough, an SNI
proxy). An ingress or proxy that ends TLS removes the client certificate, and
the operator identity with it. The server certificate must hold the name or
address that the engine connects to (`--san`), or set `server_name` in the
engine's configuration.

## Single sign-on with ABI's identity provider

People log in to the gateway with ABI's built-in identity provider. Normally
nobody needs to: ABI's engine is the only actor in the gateway's workspaces,
and ABI syncs no members.

- `issuer`: `https://<nexus host>/idp`, the value of `ABI_IDP_ISSUER`.
- `audience`: the same URL. ABI's access tokens carry the issuer as their
  `aud`, for every client.
- `rolesClaim: groups`. ABI's IdP puts the user's group names in `groups`
  when the client asks for the scope `groups`.
- `adminRole: sandbox-gateway-admins`: the **break-glass group**. Keep it
  empty. Add a person only for an incident, with the IdP's admin API, and
  remove them after it. A member is a platform admin of the gateway.
- `userRole: sandbox-gateway-users`: a group that nobody is in. OpenShell
  needs both roles or neither.
- `caConfigMapName`: when the IdP's certificate comes from a private CA, a
  ConfigMap in the release namespace with the CA in the key `ca.crt`.

The gateway reads the issuer's discovery document when it starts, so the IdP
must answer over HTTPS then. A token of a person in no group, or a
client-credentials token (it has no `groups`), is authenticated but refused
at each call (`PERMISSION_DENIED: role ... required`).

## Telemetry

`server.telemetryEnabled: false` sets `OPENSHELL_TELEMETRY_ENABLED=false` on
the gateway, which gives it to each supervisor. To check it:

```bash
kubectl -n openshell get pod openshell-0 \
  -o jsonpath='{.spec.containers[0].env[?(@.name=="OPENSHELL_TELEMETRY_ENABLED")].value}'
kubectl -n <workspace namespace> get pods -l openshell.ai/boundary-role=supervisor \
  -o jsonpath='{.items[*].spec.containers[0].env[?(@.name=="OPENSHELL_TELEMETRY_ENABLED")].value}'
```

## Backup

The database (`/var/openshell/openshell.db` in `openshell-0`, on the
`openshell-data` volume) holds the provider credentials, encrypted with the
key-encryption key in the Secret
`openshell-credential-storage-key-encryption-key` (or the Secret named in
`server.credentialStorage.existingSecret`). Back up both together: one
without the other cannot restore a credential. Take a consistent copy with
SQLite's online backup (`sqlite3 openshell.db ".backup <file>"`), or a
snapshot of the volume. Keep the CA key of `gateway-pki.sh` in the same safe
place.

## Offline install

Mirror the four images of `values.yaml` (gateway, supervisor, sandbox
runtime, default sandbox), the chart, Agent Sandbox's manifest and its
controller image (`registry.k8s.io/agent-sandbox/agent-sandbox-controller`).
Set `global.image.registry` to the mirror for the OpenShell images, and
`sandbox.image.repository` for the default sandbox image. The digests stay the
same. Put ABI's agent image in the mirror too, and use its mirror name in the
engine's templates.

## Upgrade

Each bump of OpenShell is a change that you test: new digests in
`values.yaml`, a new chart version and digest in `render_check.sh` and in
these instructions, a pass of the CI check, and a pass of the live test.

## CI check

`render_check.sh` pulls the chart at 0.1.10, checks its digest, renders it with
`values.yaml` (`helm template`, with `agentSandbox.preflight.enabled=false`),
and runs `check_rendered.py`. The check fails when telemetry is not `false`
on the gateway (or a supervisor that the chart renders), when an image has no
digest, or when the runtime class, `workspace_mode = "managed"`, the
sandboxes' NetworkPolicy, the OIDC settings (roles claim `groups`, audience =
issuer, both roles) or the operator mode is missing. The script then renders
the chart with one bad value at a time and expects the check to fail on each.
The `openshell-chart` job of `.github/workflows/pull_request.yml` runs it.

```bash
PYTHON="uv run --no-project --python 3.12 --with pyyaml==6.0.3 python" ./render_check.sh
```

## Live test (k3d)

`live/k3d_live_test.sh` makes a short-lived k3d cluster (k3s in Docker),
installs Agent Sandbox, ABI's identity provider over HTTPS at a test host name
(`live/idp_test_server.py`: the provider's own app with in-memory stores),
the PKI and the chart with `values.yaml`, then runs the adapter's Kubernetes
live test (`OpenShellAdapter_kubernetes_live_test.py`) and the SSO check
(`live/sso_check.py`), and removes all of it.

```bash
# From the repository root, with the openshell extra installed in .venv:
.deploy/kubernetes/openshell/live/k3d_live_test.sh
```

It needs docker, k3d, kubectl, helm and openssl, and about 3 GB of disk. k3d
has no KVM, so its RuntimeClass `kata-qemu` is a **stand-in** with the handler
`runc`: the test shows that the sandbox pod gets the runtime class, not that
Kata runs. It checks:

- k3s enforces NetworkPolicy;
- the engine connects as the operator (secrets read by name), and adds no
  workspace member;
- a sandbox from an image pinned by digest runs in the namespace of its
  OpenShell workspace, with the runtime class and the NetworkPolicies;
- `OPENSHELL_TELEMETRY_ENABLED=false` on the gateway and on the supervisor;
- a process stream (stdin, stdout, the exit code);
- egress: the allowed host answers, another host and another binary are
  refused;
- a granted secret shows only as a placeholder in the sandbox, and its value
  is in no process environment and no file (read from the node as root);
- delete leaves no sandbox, pod or provider;
- single sign-on: a person in the break-glass group is the gateway's admin
  with their ABI user id as the subject; a person in no group and a
  client-credentials token are refused.
