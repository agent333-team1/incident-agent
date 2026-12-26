#!/bin/bash
# 서버(ser9)에서 돌린다. flagd 플래그 하나의 기본값을 바꾼다. eval/capture.py, eval/repeat.py 의 FLAG_CMD 가 부른다.
# usage: setflag.sh <flag> <variant>  — flagd-ui 와 같은 파일(/app/data/demo.flagd.json)의 defaultVariant 만 바꾼다
K=~/.local/bin/kubectl
$K -n otel-demo exec deploy/flagd -c flagd-ui -- cat /app/data/demo.flagd.json \
 | python3 -c 'import json,sys; d=json.load(sys.stdin); f=d["flags"][sys.argv[1]]; assert sys.argv[2] in f["variants"]; print("before", sys.argv[1], f["defaultVariant"], file=sys.stderr); f["defaultVariant"]=sys.argv[2]; print(json.dumps(d, indent=2))' "$1" "$2" > /tmp/flagd_new.json \
 && $K -n otel-demo exec -i deploy/flagd -c flagd-ui -- sh -c 'cat > /app/data/demo.flagd.json' < /tmp/flagd_new.json \
 && rm -f /tmp/flagd_new.json \
 && $K -n otel-demo exec deploy/flagd -c flagd-ui -- cat /app/data/demo.flagd.json | python3 -c 'import json,sys; print("after", sys.argv[1], json.load(sys.stdin)["flags"][sys.argv[1]]["defaultVariant"])' "$1"
