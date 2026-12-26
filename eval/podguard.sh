#!/bin/bash
# 서버(ser9)에서 돌린다. otel-demo 에서 준비 안 된 파드 수 + 전체 재시작 횟수를 한 숫자로 출력한다.
# eval/capture.py 의 GUARD_CMD 가 부르고, 숫자가 켜기 전보다 커지면 장애를 바로 끈다.
~/.local/bin/kubectl -n otel-demo get pods --no-headers | awk '{split($2,a,"/"); if (a[1]!=a[2] || $3!="Running") n++; r+=$4} END{print n+r}'
