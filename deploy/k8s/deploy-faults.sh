#!/bin/bash
# 장애 스위치 서버를 현재 kubectl 컨텍스트에 띄운다. 사용: bash deploy/k8s/deploy-faults.sh
set -e
D="$(cd "$(dirname "$0")" && pwd)"; A="$D/../../agent"; K="${KUBECTL:-kubectl}"
$K create namespace incident-agent --dry-run=client -o yaml | $K apply -f -
$K -n incident-agent create configmap fault-switch-code --from-file=fault_switch.py="$A/fault_switch.py" --dry-run=client -o yaml | $K apply -f -
$K apply -f "$D/fault-switch.yaml"
$K -n incident-agent rollout restart deploy/fault-switch
$K -n incident-agent rollout status deploy/fault-switch --timeout=180s
