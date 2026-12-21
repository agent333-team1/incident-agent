#!/bin/bash
# 장애 4개를 하나씩 켰다 끄며 백데이터를 뽑는다 (eval/capture.py). 저장소 루트에서: bash eval/capture_all.sh
# 터널로 PROMETHEUS_URL, JAEGER_URL, OPENSEARCH_URL, ALERT_PROXY_URL 이 열려 있어야 한다.
set -u
PY="${PY:-.venv/Scripts/python}"
for s in ${SCENARIOS:-payment-failure product-catalog-lock kafka-queue db-down}; do
  echo "===== $s $(date -u +%FT%TZ)"
  "$PY" -u eval/capture.py "$s" "${ON_MIN:-10}" || echo "!!!!! $s 끝 상태 $?"
done
echo "===== 모두 끝 $(date -u +%FT%TZ)"
