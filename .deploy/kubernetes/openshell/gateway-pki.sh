#!/usr/bin/env bash
# The gateway's PKI, and the operator certificate of ABI's engine.
#
# OpenShell's pre-install Job makes the gateway's TLS Secrets with a CA whose
# key it does not keep, so nobody can issue an operator certificate from it.
# This script makes the PKI before the install instead, and keeps the CA key
# with you. The Job then sees the TLS Secrets and makes only the sandbox JWT
# keys.
#
#   gateway-pki.sh issue DIR [--service NAME] [--namespace NS] [--san NAME]...
#       Makes (or keeps) DIR/ca.{crt,key}, then issues DIR/server, DIR/client
#       (the chart's client Secret) and DIR/operator (OU=operator: ABI's
#       engine). Run it again to renew the certificates with the same CA.
#       --service is the gateway's Service, the chart's full name (default
#       openshell); --san adds a name or address of the server certificate,
#       such as the address that the engine connects to.
#   gateway-pki.sh secrets DIR [--namespace NS]
#       Puts openshell-server-tls and openshell-client-tls in the namespace
#       (kubectl, with the current context). Run it before `helm install`.
#   gateway-pki.sh dotenv DIR FILE
#       Writes OPENSHELL_CA_CERT, OPENSHELL_CLIENT_CERT and OPENSHELL_CLIENT_KEY
#       (base64 of the PEM, one line each) into the dotenv FILE of ABI's secret
#       service, mode 0600. It prints only the names.
#
# Keys are EC P-256, files are mode 0600, and no value is printed. The operator
# key can read every credential granted to a sandbox (GetProviderCredentials):
# keep it only in ABI's secret service, and keep the CA key offline.
set -euo pipefail
umask 077

die() { echo "gateway-pki.sh: $*" >&2; exit 2; }
[[ $# -ge 2 ]] || die "usage: issue|secrets DIR [options], or dotenv DIR FILE"
command="$1"
dir="$2"
shift 2

service="openshell"
namespace="openshell"
sans=()
days="${PKI_DAYS:-397}"
operator_cn="${OPERATOR_CN:-abi-engine}"

options() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --service) service="$2"; shift 2 ;;
      --namespace) namespace="$2"; shift 2 ;;
      --san) sans+=("$2"); shift 2 ;;
      *) die "unknown option $1" ;;
    esac
  done
}

key() { openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$1" 2>/dev/null; }

# leaf NAME SUBJECT EXTENSIONS
leaf() {
  local name="$1" subject="$2" ext="$3"
  mkdir -p "$dir/$name"
  key "$dir/$name/tls.key"
  openssl req -new -key "$dir/$name/tls.key" -subj "$subject" -out "$dir/$name/tls.csr"
  printf '%s\n' "$ext" >"$dir/$name/ext.cnf"
  openssl x509 -req -in "$dir/$name/tls.csr" -CA "$dir/ca.crt" -CAkey "$dir/ca.key" \
    -CAcreateserial -days "$days" -sha256 -extfile "$dir/$name/ext.cnf" \
    -out "$dir/$name/tls.crt" 2>/dev/null
  rm -f "$dir/$name/tls.csr" "$dir/$name/ext.cnf"
  echo "issued $name: $(openssl x509 -in "$dir/$name/tls.crt" -noout -subject)"
}

issue() {
  mkdir -p "$dir"
  if [[ ! -f "$dir/ca.key" ]]; then
    key "$dir/ca.key"
    openssl req -x509 -new -key "$dir/ca.key" -sha256 -days 3650 \
      -subj "/O=openshell/CN=openshell-ca" \
      -addext "basicConstraints=critical,CA:TRUE" \
      -addext "keyUsage=critical,keyCertSign,cRLSign" \
      -addext "subjectKeyIdentifier=hash" \
      -out "$dir/ca.crt"
    echo "made the CA"
  else
    echo "kept the CA"
  fi
  local alt="DNS:$service,DNS:$service.$namespace,DNS:$service.$namespace.svc"
  alt+=",DNS:$service.$namespace.svc.cluster.local,DNS:localhost,IP:127.0.0.1"
  local san
  for san in "${sans[@]}"; do
    if [[ "$san" =~ ^[0-9.]+$ || "$san" == *:* ]]; then alt+=",IP:$san"; else alt+=",DNS:$san"; fi
  done
  local common="authorityKeyIdentifier=keyid
basicConstraints=critical,CA:FALSE"
  leaf server "/CN=openshell-server" "$common
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectAltName=$alt"
  leaf client "/OU=openshell-user/CN=openshell-client" "$common
keyUsage=critical,digitalSignature
extendedKeyUsage=clientAuth"
  leaf operator "/OU=operator/CN=$operator_cn" "$common
keyUsage=critical,digitalSignature
extendedKeyUsage=clientAuth"
}

secret() {
  local name="$1" part="$2"
  kubectl create secret generic "$name" --namespace "$namespace" \
    --type kubernetes.io/tls \
    --from-file "tls.crt=$dir/$part/tls.crt" \
    --from-file "tls.key=$dir/$part/tls.key" \
    --from-file "ca.crt=$dir/ca.crt" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  echo "secret $namespace/$name applied"
}

dotenv() {
  local file="$1" tmp name value
  touch "$file"
  chmod 600 "$file"
  tmp="$(mktemp "$file.XXXXXX")"
  grep -v -E '^(OPENSHELL_CA_CERT|OPENSHELL_CLIENT_CERT|OPENSHELL_CLIENT_KEY)=' "$file" >"$tmp" || true
  for name in OPENSHELL_CA_CERT OPENSHELL_CLIENT_CERT OPENSHELL_CLIENT_KEY; do
    case "$name" in
      OPENSHELL_CA_CERT) value="$dir/ca.crt" ;;
      OPENSHELL_CLIENT_CERT) value="$dir/operator/tls.crt" ;;
      OPENSHELL_CLIENT_KEY) value="$dir/operator/tls.key" ;;
    esac
    printf '%s=%s\n' "$name" "$(base64 -w0 "$value")" >>"$tmp"
  done
  mv "$tmp" "$file"
  echo "wrote OPENSHELL_CA_CERT, OPENSHELL_CLIENT_CERT, OPENSHELL_CLIENT_KEY to $file"
}

case "$command" in
  issue) options "$@"; issue ;;
  secrets)
    options "$@"
    secret openshell-server-tls server
    secret openshell-client-tls client
    ;;
  dotenv) [[ $# -eq 1 ]] || die "usage: dotenv DIR FILE"; dotenv "$1" ;;
  *) die "unknown command $command" ;;
esac
