#!/usr/bin/env bash
# 조사 기록 보관소를 올린다 (#31). 저장소 루트에서: bash deploy/k8s/deploy-archive.sh
# 정답지가 늘면 --from-file 줄과 archive.yaml 의 items 를 같이 늘린다.
set -euo pipefail
K=${KUBECTL:-kubectl}
$K -n incident-agent create configmap incident-archive-code \
  --from-file=agent/archive.py --from-file=agent/archive.html --from-file=agent/control.html --from-file=agent/schemas.py \
  --from-file=eval/grader.py --from-file=eval/answers.py --from-file=eval/answers/payment-failure.json --from-file=eval/answers/db-down.json \
  --dry-run=client -o yaml | $K apply -f -
$K apply -f deploy/k8s/archive.yaml
$K -n incident-agent rollout restart deploy/incident-archive
$K -n incident-agent rollout status deploy/incident-archive --timeout=180s
