#!/bin/bash
# 감시 프로그램과 알람 프록시를 현재 kubectl 컨텍스트에 띄운다. 사용: bash deploy/k8s/deploy.sh
set -e
D="$(cd "$(dirname "$0")" && pwd)"; A="$D/../../agent"; K="${KUBECTL:-kubectl}"
$K create namespace incident-agent --dry-run=client -o yaml | $K apply -f -
$K -n incident-agent create configmap incident-agent-code \
  --from-file=schemas.py="$A/schemas.py" --from-file=alert_proxy.py="$A/alert_proxy.py" --from-file=watcher.py="$A/watcher.py" \
  --from-file=tools__init__.py="$A/tools/__init__.py" --from-file=tools_common.py="$A/tools/common.py" \
  --from-file=tools_prometheus.py="$A/tools/prometheus.py" --dry-run=client -o yaml | $K apply -f -
$K apply -f "$D/watch-proxy.yaml"
$K -n incident-agent rollout restart deploy/alert-proxy deploy/incident-watcher
$K -n incident-agent rollout status deploy/alert-proxy --timeout=180s
$K -n incident-agent rollout status deploy/incident-watcher --timeout=180s
