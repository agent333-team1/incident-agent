# 백데이터 정리 (2026-12-20, ser9 OTel Demo)

장애를 하나씩 켜고 10분 둔 뒤 끄고, 복구를 확인하며 녹화했다. 묶음은 모두 17개다(장애 13종, 필수 4종은 두 번).
모든 장애는 꺼졌다. payment와 astronomy-db는 1개로 되돌렸고, 켜진 플래그는 없다.

## 묶음 하나에 든 것 (`eval/backdata/<시나리오>/<켠 시각>/`)

| 파일 | 내용 |
|---|---|
| `answer.json` | 정답(culprit, traps), 켠 시각·끈 시각·복구 시각, 켜진 동안 최고값, split, 감시 결과, 사례 카드(학습용만) |
| `metrics.json.gz` | Prometheus 30초 간격: 서비스별 요청 수, 에러율, p95 |
| `logs.json.gz` | OpenSearch 경고 이상 로그 (최대 1000건) |
| `traces.json.gz` | Jaeger 에러 트레이스 15개, 느린 트레이스 15개 (요약과 원본 스팬) |
| `alert.json` | 감시 프로그램 경보 기록 |
| `capture.json` | 수집 설정과 건수 |

`.gz` 세 파일(metrics, logs, traces)은 크기 때문에 gzip 으로 압축해 둡니다 (17묶음 106MB → 6MB). 열어 보려면 `zcat traces.json.gz | head` 또는 Python `gzip.open(path, "rt")`.

`eval/backdata/index.json`에 묶음 전체 목록이 있다.

## 학습용과 시험용

- **train**: 사례 카드로 만들어 에이전트에게 보여 줘도 된다. 사례 카드는 `answer.json`의 `case_card`에 있다(증상, 원인, 헷갈린 원인, 확인 방법, 해결).
- **test**: 에이전트에게 보여 주지 않는다.
- 필수 4개는 첫 녹화가 train, 두 번째 녹화가 test다.
- 증상이 비슷하지만 원인이 다른 것과 장애가 아닌 것은 처음부터 test로 뒀다. payment-unreachable, payment-down, kafka-consumer-dead, normal, product-catalog-failure, traffic-flood가 여기에 해당한다. 외운 것인지 구분한 것인지 보려는 것이다.
- 나머지(ad, cart, recommendation-cache)는 train이다.

## 결과 한눈에

| 시나리오 | split | 정답 | 감시가 정답 서비스에 경보 | 첫 경보 |
|---|---|---|---|---|
| payment-failure #1 / #2 | train / test | payment | O / O | 2분 28초 / 1분 37초 |
| product-catalog-lock #1 / #2 | train / test | product-catalog | O / O | 1분 53초 / 51초 |
| kafka-queue #1 / #2 | train / test | kafka (주문 큐 과부하) | X / X (fraud-detection 증상만) | 2분 18초 / 1분 46초 |
| db-down #1 / #2 | train / test | astronomy-db | X (DB는 감시 대상 아님, 다섯 곳 동시 경보) | 2분 14초 / 1분 41초 |
| payment-unreachable | test | checkout (잘못된 결제 주소) | O | |
| payment-down | test | payment (파드 0개) | X (payment 지표가 사라짐) | |
| cart-failure | train | cart | X | |
| ad-failure | train | ad | O | |
| recommendation-cache | train | recommendation | X (frontend 증상만) | |
| kafka-consumer-dead | test | fraud-detection (소비 멈춤) | X | |
| normal | test | 장애 없음 | checkout 거짓 경보 | |
| product-catalog-failure | test | 장애 없음 (서버 플래그 조건 때문에 장애가 안 남) | checkout 거짓 경보 | |
| traffic-flood | test | 장애 없음 (요청 3.5배, 에러 0) | checkout 거짓 경보 | |

## 감시 프로그램 개선 거리 (관측에서 나온 것)

1. **checkout 거짓 경보**: 요청이 초당 0.07건 정도라 주문 몇 건이 p95를 4~5초로 끌어올린다. 장애가 없을 때도 계속 경보가 울린다. 요청이 적은 서비스는 p95 경보를 끄거나 최소 요청 수 조건을 둬야 한다.
2. **처리가 멈춘 것을 못 잡는다**(kafka-consumer-dead): 요청 수가 0으로 떨어지는 규칙이 필요하다.
3. **사라진 서비스를 못 잡는다**(payment-down): 지표가 사라지면 감시 표에서 빠진다.
4. **원인 대신 증상에 경보가 몰린다**(db-down, recommendation-cache): 원인을 고르는 것은 에이전트의 몫이고, 평가할 가치가 큰 문제다.

## 알려 둘 것

- 알림 창구는 에이전트 서버가 없어 502로 끝나서 사건 기록이 없다. 그래서 경보는 감시 프로그램 로그에서 옮겼다.
- 복구 확인은 최근 2분 동안 요청이 없으면(값 없음) 정상으로 센다. 요청이 적은 checkout 쪽은 이 때문에 약하게 확인된 것이 있다.
- ad-failure 앞쪽 구간에 직전 cart 장애의 redis 로그 5건이 섞여 있다.
- 정답지의 `observed` 칸은 녹화에서 본 것을 한 줄로 적은 것이다.

## 다시 만드는 법

```
bash eval/capture_all.sh                 # SCENARIOS="..." 로 고른다
kubectl -n incident-agent logs deploy/incident-watcher > watcher.log
python eval/finalize.py watcher.log      # split, alert.json, index.json
```
