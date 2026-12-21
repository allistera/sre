#!/usr/bin/env bash
# Install verified Linux x86-64 tools on the ephemeral GitHub runner.
set -euo pipefail
tests=$(find tests/kubernetes-policies -name kyverno-test.yaml -print -quit)
cd "$(mktemp -d)"
mkdir bin
echo "$PWD/bin" >> "$GITHUB_PATH"

download() {
  curl --fail --silent --show-error --location --retry 3 "$1" -o "$2"
  echo "$3  $2" | sha256sum --check
}

download https://get.helm.sh/helm-v4.3.3-linux-amd64.tar.gz helm.tar.gz \
  6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
tar -xzf helm.tar.gz -C bin --strip-components=1 linux-amd64/helm

case "$1" in
  validate)
    download https://github.com/yannh/kubeconform/releases/download/v0.8.0/kubeconform-linux-amd64.tar.gz kubeconform.tar.gz \
      9bc2bffbf71f261128533edaf912153948b7ff238f9a531ae6d34466ec287883
    tar -xzf kubeconform.tar.gz -C bin kubeconform
    download https://github.com/prometheus/prometheus/releases/download/v3.17.0/prometheus-3.17.0.linux-amd64.tar.gz prometheus.tar.gz \
      9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427
    tar -xzf prometheus.tar.gz -C bin --strip-components=1 prometheus-3.17.0.linux-amd64/promtool
    if [[ -n "$tests" ]]; then
      download https://github.com/kyverno/kyverno/releases/download/v1.20.0/kyverno-cli_v1.20.0_linux_x86_64.tar.gz kyverno.tar.gz \
        06b8f3ca7b5626473be8fb4d343ad54ab84e317142766f72420e7d44b80942e2
      tar -xzf kyverno.tar.gz -C bin kyverno
    fi
    ;;
  deploy)
    download https://github.com/argoproj/argo-cd/releases/download/v3.6.6/argocd-linux-amd64 bin/argocd \
      7d501846c7fadf6e2cd3d077fb522f5464f9000b795c0530a154ed080dba8a51
    chmod +x bin/argocd
    ;;
  *)
    exit 1
    ;;
esac
