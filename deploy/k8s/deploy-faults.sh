#!/bin/bash
# 장애 스위치 서버를 현재 kubectl 컨텍스트에 띄운다. 사용: bash deploy/k8s/deploy-faults.sh
# 토큰이 없으면 새로 만든다. 값 보기: kubectl -n incident-agent get secret fault-switch-token -o jsonpath='{.data.token}' | base64 -d
set -e
D="$(cd "$(dirname "$0")" && pwd)"; A="$D/../../agent"; K="${KUBECTL:-kubectl}"
$K create namespace incident-agent --dry-run=client -o yaml | $K apply -f -
$K -n incident-agent get secret fault-switch-token >/dev/null 2>&1 \
  || $K -n incident-agent create secret generic fault-switch-token --from-literal=token="$(head -c 24 /dev/urandom | base64 | tr -d '/+=')"
$K -n incident-agent create configmap fault-switch-code --from-file=fault_switch.py="$A/fault_switch.py" --dry-run=client -o yaml | $K apply -f -
$K apply -f "$D/fault-switch.yaml"
$K -n incident-agent rollout restart deploy/fault-switch
$K -n incident-agent rollout status deploy/fault-switch --timeout=180s
