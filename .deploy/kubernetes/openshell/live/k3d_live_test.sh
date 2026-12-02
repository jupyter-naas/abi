#!/usr/bin/env bash
# The live test of ABI's OpenShell values on a short-lived k3d cluster.
#
# It makes, then removes (unless KEEP=1):
# - a Docker network and a k3d cluster (k3s in Docker) with a local registry;
# - Agent Sandbox, and a STAND-IN RuntimeClass with the Kata name of
#   ../values.yaml whose handler is runc (k3d has no KVM: Kata itself is not
#   tested here);
# - ABI's identity provider over HTTPS at a test host name that the cluster
#   resolves (idp_test_server.py), with its own test CA;
# - the gateway PKI and the engine's operator certificate (../gateway-pki.sh),
#   and the gateway, installed from OpenShell's chart with ../values.yaml and
#   only the test values (k3d-values.yaml, the issuer);
# - a small sandbox image (sandbox-image/), pushed to the registry.
# Then it runs the adapter's Kubernetes live test
# (OpenShellAdapter_kubernetes_live_test.py) and the SSO check (sso_check.py).
#
# Needs docker, k3d, kubectl, helm and openssl on PATH, ABI's environment
# (ABI_PYTHON, default <repo>/.venv/bin/python, with the openshell extra), and
# about 3 GB of disk. Every Docker object is named with PREFIX and labeled
# with LABEL. Test keys and certificates stay in WORK (mode 0700) and go with
# it. No secret value is printed.
#
# Settings: PREFIX (abi-sbx-live), LABEL (abi.test=openshell-live), WORK,
# SUBNET (172.29.72), API_PORT (27443), GATEWAY_PORT (27444), REGISTRY_PORT
# (27445), IDP_PORT (27446), KEEP (0).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY="$(dirname "$HERE")"
REPO="$(cd "$DEPLOY/../../.." && pwd)"
ABI_PYTHON="${ABI_PYTHON:-$REPO/.venv/bin/python}"
PREFIX="${PREFIX:-abi-sbx-live}"
LABEL="${LABEL:-abi.test=openshell-live}"
WORK="${WORK:-$(mktemp -d)}"
SUBNET="${SUBNET:-172.29.72}"
API_PORT="${API_PORT:-27443}"
GATEWAY_PORT="${GATEWAY_PORT:-27444}"
REGISTRY_PORT="${REGISTRY_PORT:-27445}"
IDP_PORT="${IDP_PORT:-27446}"
KEEP="${KEEP:-0}"

CHART="oci://quay.io/ai-openshell/charts/openshell"
CHART_VERSION="0.1.10"
CHART_DIGEST="$(awk -F'"' '/^CHART_DIGEST=/ {print $2}' "$DEPLOY/render_check.sh")"
K3S_IMAGE="rancher/k3s:v1.35.5-k3s1@sha256:2074403abe1bded11ef3dde09d457e13be8e0b64c218b1c4f8269b4565cfbc65"
AGENT_SANDBOX="https://github.com/kubernetes-sigs/agent-sandbox/releases/download/v1.0.12/sandbox.yaml"
AGENT_SANDBOX_SHA256="9c400c9d875061088c28598525b7ec37a5c2cb50460804c6b6f53f5fc37301ff"
RUNTIME_CLASS="$(awk '/^  defaultRuntimeClassName:/ {print $2}' "$DEPLOY/values.yaml")"
IDP_HOST="idp.openshell.test"
GATEWAY_IP="$SUBNET.1"
ISSUER="https://$IDP_HOST:$IDP_PORT/idp"
NETWORK="$PREFIX-net"
REGISTRY="$PREFIX-registry"
NODE="k3d-$PREFIX-server-0"
# Images this test may pull: removed at the end only when they were not here.
IMAGES=(ghcr.io/k3d-io/k3d-tools:5.9.0 ghcr.io/k3d-io/k3d-proxy:5.9.0 "${K3S_IMAGE%%:*}@${K3S_IMAGE#*@}" registry:2)

mkdir -p "$WORK"
chmod 700 "$WORK"
export KUBECONFIG="$WORK/kubeconfig"
umask 077
say() { echo "== $*"; }

absent=()
for image in "${IMAGES[@]}"; do
  docker image inspect "$image" >/dev/null 2>&1 || absent+=("$image")
done
idp_pid=""

cleanup() {
  local code=$?
  if [[ "$KEEP" == "1" ]]; then
    say "KEEP=1: cluster $PREFIX and $WORK stay (remove them by hand)"
    return
  fi
  say "cleanup"
  [[ -n "$idp_pid" ]] && kill "$idp_pid" 2>/dev/null || true
  k3d cluster delete "$PREFIX" >/dev/null 2>&1 || true
  k3d registry delete "$REGISTRY" >/dev/null 2>&1 || true
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
  docker image rm "127.0.0.1:$REGISTRY_PORT/$PREFIX-sandbox:live" >/dev/null 2>&1 || true
  for image in "${absent[@]}"; do docker image rm "$image" >/dev/null 2>&1 || true; done
  rm -rf "$WORK"
  exit "$code"
}
trap cleanup EXIT

say "cluster $PREFIX (k3s by digest, network $NETWORK, $IDP_HOST -> $GATEWAY_IP)"
docker network create --label "$LABEL" --subnet "$SUBNET.0/24" --gateway "$GATEWAY_IP" "$NETWORK" >/dev/null
k3d cluster create "$PREFIX" --image "$K3S_IMAGE" --network "$NETWORK" \
  --api-port "127.0.0.1:$API_PORT" -p "127.0.0.1:$GATEWAY_PORT:30444@server:0" \
  --registry-create "$REGISTRY:127.0.0.1:$REGISTRY_PORT" \
  --runtime-label "$LABEL@server:0" --host-alias "$GATEWAY_IP:$IDP_HOST" \
  --k3s-arg "--disable=traefik@server:0" \
  --kubeconfig-update-default=false --kubeconfig-switch-context=false --wait >/dev/null
k3d kubeconfig get "$PREFIX" >"$KUBECONFIG"
kubectl get nodes

say "NetworkPolicy is enforced"
kubectl create namespace np-check >/dev/null
kubectl -n np-check run web --image=registry.k8s.io/e2e-test-images/agnhost:2.53 \
  --labels app=web --port 8080 -- netexec --http-port 8080 >/dev/null
kubectl -n np-check expose pod web --port 8080 >/dev/null
kubectl -n np-check run probe --image=registry.k8s.io/e2e-test-images/agnhost:2.53 \
  --restart=Never --command -- sleep 600 >/dev/null
kubectl -n np-check wait --for=condition=Ready pod/web pod/probe --timeout=180s >/dev/null
fetch() { kubectl -n np-check exec probe -- sh -c 'wget -q -T 3 -O- http://web:8080/hostname 2>/dev/null || echo refused'; }
for _ in $(seq 30); do  # the Service needs its endpoint first
  before="$(fetch)"
  [[ "$before" == "web" ]] && break
  sleep 2
done
kubectl -n np-check apply -f - >/dev/null <<'EOF'
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: deny-all}
spec: {podSelector: {}, policyTypes: [Ingress]}
EOF
sleep 5
after="$(fetch)"
echo "before a deny-all policy: $before; after: $after"
[[ "$before" == "web" && "$after" == "refused" ]]
kubectl delete namespace np-check --wait=false >/dev/null

say "Agent Sandbox and the stand-in RuntimeClass $RUNTIME_CLASS (handler runc)"
curl -sSfL -o "$WORK/agent-sandbox.yaml" "$AGENT_SANDBOX"
echo "$AGENT_SANDBOX_SHA256  $WORK/agent-sandbox.yaml" | sha256sum -c --quiet
kubectl apply -f "$WORK/agent-sandbox.yaml" >/dev/null
kubectl -n agent-sandbox-system rollout status deploy --timeout=180s
kubectl apply -f - <<EOF
# STAND-IN for the test: the Kata name of ABI's values, run by runc (no KVM).
apiVersion: node.k8s.io/v1
kind: RuntimeClass
metadata:
  name: $RUNTIME_CLASS
  labels:
    openshell.ai/sandbox-attachable: "true"
    abi.test/stand-in: "true"
handler: runc
EOF

say "sandbox image"
image_tag="127.0.0.1:$REGISTRY_PORT/$PREFIX-sandbox:live"
docker build -q --label "$LABEL" -t "$image_tag" "$HERE/sandbox-image" >/dev/null
digest="$(docker push "$image_tag" | awk '/digest: sha256:/ {print $3}')"
IMAGE="$REGISTRY:5000/$PREFIX-sandbox@$digest"
echo "$IMAGE"

say "identity provider at $ISSUER"
mkdir -p "$WORK/idp-pki"
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$WORK/idp-pki/ca.key" 2>/dev/null
openssl req -x509 -new -key "$WORK/idp-pki/ca.key" -days 2 -subj "/CN=identity provider test CA" \
  -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign" \
  -out "$WORK/idp-pki/ca.crt"
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$WORK/idp-pki/tls.key" 2>/dev/null
openssl req -new -key "$WORK/idp-pki/tls.key" -subj "/CN=$IDP_HOST" -out "$WORK/idp-pki/tls.csr"
printf 'subjectAltName=DNS:%s\nextendedKeyUsage=serverAuth\nauthorityKeyIdentifier=keyid\n' "$IDP_HOST" >"$WORK/idp-pki/ext.cnf"
openssl x509 -req -in "$WORK/idp-pki/tls.csr" -CA "$WORK/idp-pki/ca.crt" -CAkey "$WORK/idp-pki/ca.key" \
  -CAcreateserial -days 2 -sha256 -extfile "$WORK/idp-pki/ext.cnf" -out "$WORK/idp-pki/tls.crt" 2>/dev/null
"$ABI_PYTHON" -I "$HERE/idp_test_server.py" --issuer "$ISSUER" --bind "$GATEWAY_IP" \
  --port "$IDP_PORT" --cert "$WORK/idp-pki/tls.crt" --key "$WORK/idp-pki/tls.key" \
  --redirect-uri "http://127.0.0.1:$((IDP_PORT + 1))/callback" --out "$WORK/idp" \
  >"$WORK/idp.log" 2>&1 &
idp_pid=$!
for _ in $(seq 60); do
  grep -q "identity provider at" "$WORK/idp.log" 2>/dev/null && break
  sleep 0.5
done
curl -sSf --cacert "$WORK/idp-pki/ca.crt" --resolve "$IDP_HOST:$IDP_PORT:$GATEWAY_IP" \
  "$ISSUER/.well-known/openid-configuration" | "$ABI_PYTHON" -c \
  'import json,sys; d=json.load(sys.stdin); print("issuer", d["issuer"], "jwks", d["jwks_uri"])'

say "gateway PKI, Secrets, and the chart $CHART_VERSION"
"$DEPLOY/gateway-pki.sh" issue "$WORK/gateway-pki"
kubectl create namespace openshell >/dev/null
"$DEPLOY/gateway-pki.sh" secrets "$WORK/gateway-pki" --namespace openshell
kubectl -n openshell create configmap idp-ca --from-file "ca.crt=$WORK/idp-pki/ca.crt" >/dev/null
pulled="$(helm pull "$CHART" --version "$CHART_VERSION" -d "$WORK" 2>&1)"
[[ "$(awk '/^Digest:/ {print $2}' <<<"$pulled")" == "$CHART_DIGEST" ]]
echo "chart $CHART_VERSION, digest $CHART_DIGEST"
helm install openshell "$WORK/openshell-$CHART_VERSION.tgz" -n openshell \
  -f "$DEPLOY/values.yaml" -f "$HERE/k3d-values.yaml" \
  --set "server.oidc.issuer=$ISSUER" --set "server.oidc.audience=$ISSUER" \
  --wait --timeout 5m >/dev/null
kubectl -n openshell get pods
kubectl -n openshell logs openshell-0 | grep -E "operator authentication|OIDC JWT validation|JWKS keys loaded" | cut -c29-

say "the engine's secrets (by name), and a test value to grant"
"$DEPLOY/gateway-pki.sh" dotenv "$WORK/gateway-pki" "$WORK/engine.env"
printf 'ABI_LIVE_TEST_SECRET=%s\n' "$(openssl rand -hex 24)" >>"$WORK/engine.env"

say "the adapter's Kubernetes live test"
(
  cd "$REPO"
  OPENSHELL_K8S_LIVE_TEST=1 \
  OPENSHELL_LIVE_GATEWAY="127.0.0.1:$GATEWAY_PORT" \
  OPENSHELL_LIVE_DOTENV="$WORK/engine.env" \
  OPENSHELL_LIVE_IMAGE="$IMAGE" \
  OPENSHELL_LIVE_RUNTIME_CLASS="$RUNTIME_CLASS" \
  OPENSHELL_LIVE_GATEWAY_NAMESPACE=openshell \
  OPENSHELL_LIVE_NODE_EXEC="docker exec -i $NODE" \
  "$ABI_PYTHON" -m pytest \
    libs/naas-abi-core/naas_abi_core/services/coding_environment/adapters/secondary/OpenShellAdapter_kubernetes_live_test.py \
    --import-mode=importlib -q -s -p no:warnings -p no:cacheprovider
)

say "single sign-on through ABI's identity provider"
"$ABI_PYTHON" -W ignore "$HERE/sso_check.py" --idp-out "$WORK/idp" --idp-ca "$WORK/idp-pki/ca.crt" \
  --resolve "$IDP_HOST=$GATEWAY_IP" --gateway "127.0.0.1:$GATEWAY_PORT" \
  --gateway-ca "$WORK/gateway-pki/ca.crt"

say "OK: the live test passed (Kata itself: not tested, the RuntimeClass is a stand-in)"
