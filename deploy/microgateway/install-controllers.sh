#!/usr/bin/env bash
# Run after installing K3s with Traefik disabled and ServiceLB enabled.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
source versions.env

: "${1:?Usage: bash deploy/microgateway/install-controllers.sh /absolute/path/to/microgateway-license.txt}"
license_path=$(realpath "$1")
[[ -s "$license_path" ]] || { echo 'Missing or empty Microgateway license file.' >&2; exit 2; }
command -v helm >/dev/null
command -v kubectl >/dev/null

if kubectl -n kube-system get service traefik >/dev/null 2>&1; then
  echo 'Traefik is still installed. On a dedicated VPS disable Traefik first so ServiceLB can bind ports 80/443.' >&2
  exit 1
fi

# K3s 1.37+ manages stable Gateway API CRDs independently of Traefik. Only
# bootstrap older clusters without a Gateway API bundle or native K3s chart.
existing_crds=$(kubectl get crd -o name)
if ! grep -qE '\.gateway\.networking\.k8s\.io$' <<< "$existing_crds"; then
  native_chart=$(kubectl -n kube-system get helmcharts.helm.cattle.io gateway-api-crd --ignore-not-found -o name)
  if [[ -n "$native_chart" ]]; then
    echo 'Waiting for the K3s gateway-api-crd chart.'
  else
    echo "No Gateway API CRDs found; installing ${GATEWAY_API_VERSION}."
    kubectl create -f "https://github.com/kubernetes-sigs/gateway-api/releases/download/${GATEWAY_API_VERSION}/standard-install.yaml"
  fi
fi
for crd in gatewayclasses.gateway.networking.k8s.io gateways.gateway.networking.k8s.io httproutes.gateway.networking.k8s.io; do
  kubectl wait --for=create --timeout=120s "crd/$crd"
  kubectl wait --for=condition=Established --timeout=120s "crd/$crd"
  [[ "$(kubectl get crd "$crd" -o jsonpath='{.spec.versions[?(@.name=="v1")].served}')" == 'true' ]] || {
    echo "Required API gateway.networking.k8s.io/v1 is not served for $crd." >&2; exit 1;
  }
done

kubectl create namespace airlock-microgateway-system --dry-run=client -o yaml | kubectl apply -f -
kubectl -n airlock-microgateway-system create secret generic airlock-microgateway-license \
  --from-file="microgateway-license.txt=${license_path}" --dry-run=client -o yaml | kubectl apply --server-side -f -

# Manage CRDs only via kubectl, including upgrades. Skip the automatic Helm CRD
# installation to avoid server-side apply field-manager conflicts in Helm 4.
kubectl apply --server-side -k "https://github.com/airlock/microgateway/deploy/charts/airlock-microgateway/crds/?ref=${MICROGATEWAY_VERSION}"
kubectl wait --for=condition=Established --timeout=120s crd/gatewayparameters.microgateway.airlock.com crd/contentsecuritypolicies.microgateway.airlock.com
helm upgrade --install airlock-microgateway oci://quay.io/airlockcharts/microgateway \
  --version "$MICROGATEWAY_VERSION" --namespace airlock-microgateway-system \
  -f operator-values.yaml --skip-crds --wait --timeout 5m

# The chart may install this GatewayClass itself. Never replace another controller's class.
if kubectl get gatewayclass airlock-microgateway >/dev/null 2>&1; then
  [[ "$(kubectl get gatewayclass airlock-microgateway -o jsonpath='{.spec.controllerName}')" == 'microgateway.airlock.com/gatewayclass-controller' ]] || {
    echo 'Existing GatewayClass airlock-microgateway uses a different controller.' >&2; exit 1;
  }
else
  kubectl apply -f bootstrap/gatewayclass.yaml
fi
kubectl wait --for=condition=Accepted --timeout=180s gatewayclass/airlock-microgateway

helm upgrade --install cert-manager oci://quay.io/jetstack/charts/cert-manager \
  --version "$CERT_MANAGER_VERSION" --namespace cert-manager --create-namespace \
  -f cert-manager-values.yaml --wait --timeout 5m

echo 'Controllers installed. Continue with certificate bootstrap in deploy/microgateway/README.md.'
