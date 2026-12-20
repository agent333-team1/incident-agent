# 백엔드 개발자 관점: OTel Demo에서 낼 수 있는 에러와 알아채는 법

2026-12-20 B(wood). 장애 스위치(flagd)로 낼 수 있는 에러를 **서비스 코드 입장**에서 정리했다.
플래그 목록은 OTel Demo 저장소 main 의 `src/flagd/demo.flagd.json` 기준이다. ser9 는 3.2.0 이라 일부 플래그(예: `cartMetricCardinalityOverflow`, `webInteractionSlowdown`)는 없을 수 있다(장비 접속 후 확인 필요).

- **감시**: `agent/watcher.py` 가 30초마다 서비스별 스팬 에러율(≥5%)과 p95(≥1500ms)를 보고 2번 연속 넘으면 `/investigate` 호출
- **분석**: 서비스 담당 AI 가 에러 트레이스 → 처음 실패한 스팬과 예외 → 같은 시간 에러 로그 → 에러율 추세 순서로 확인

## 1. 감시 프로그램이 잡는 것 (스팬 에러율·응답 시간이 오른다)

| 플래그 | 백엔드에서 보이는 증상 | 경보가 울리는 서비스 (예상) | 실패가 시작된 곳·단서 | 헷갈리는 원인 |
|---|---|---|---|---|
| `paymentFailure` (n%) | 주문 일부 실패 | payment, checkout | payment `Charge` 스팬 오류, 예외 메시지, payment 에러 로그 | 외부 결제사 장애, checkout 코드 버그 |
| `paymentUnreachable` | 주문 전부 실패 | checkout | checkout 의 payment 호출 스팬이 연결 오류(payment 쪽 스팬 없음) | payment 코드 버그 (실제는 주소·연결 문제) |
| `productCatalogFailure` | 특정 상품 하나만 안 열림 | product-catalog, frontend | `GetProduct` 스팬 오류, 특정 상품 ID 속성 | 상품 서비스 전체 장애 (실제는 한 상품만) |
| `cartFailure` (n%) | 장바구니 일부 실패 | cart, frontend | cart 스팬 오류와 예외 | Valkey 장애 |
| `valkeyMemoryPressure` | 장바구니 담기 실패 | cart | cart 스팬 오류, 로그에 OOM(쓰기 거부) | cart 코드 버그 (실제는 캐시 메모리 설정) |
| `adFailure` | 광고만 안 나옴 | ad | ad 스팬 오류 | 손님 영향이 작아 다른 장애의 **함정**으로 쓰기 좋음 |
| `productCatalogLockContention` | 상품 페이지 전반 느림 | product-catalog (p95) | DB 쿼리 스팬이 길다 | 트래픽 증가 |
| `intlShippingSlowdown` | 해외 배송 견적만 느림 | shipping (p95, 일부만 느려 평균 묻힘) | 비미국 주소 요청 스팬만 길다 | 배송 서비스 전체 지연 |
| `adHighCpu`, `adManualGc` | 광고 응답 지연 | ad (p95) | ad 스팬 지연, 오류는 없음 | 네트워크 |
| `recommendationCacheFailure` | 추천 느려짐 | recommendation (p95, 서서히) | 스팬 지연이 점점 증가 | 정상 트래픽 증가 |

## 2. 감시 프로그램이 못 잡는 것 (스팬 에러·지연이 거의 없다)

| 플래그 | 이유 | 대신 볼 것 (다른 담당) |
|---|---|---|
| `kafkaQueueProblems`, `kafkaConsumerDead` | 주문 API 는 정상. 소비자 lag 만 늘어난다 | Kafka lag 지표 → 의존성 담당 |
| `emailMemoryLeak` | 메모리가 서서히 오르다 재시작 | 파드 메모리·재시작 → 인프라 담당 |
| `failedReadinessProbe` | 쿠버네티스 준비 상태 실패 | 파드 상태 → 인프라 담당 |
| `imageSlowLoad`, `webInteractionSlowdown` | 브라우저 쪽 지연, 서버 지표는 정상 | 브라우저 측정(우리 범위 밖) |
| `loadGeneratorFloodHomepage` | 요청 수 폭증. 지연이 오르면 p95 로 잡히지만 원인은 트래픽 | 요청 수(rps) → 추가 확인 |
| `emitRawPii`, `cartMetricCardinalityOverflow` | 장애가 아님(개인정보 노출, 지표 폭발 시험) | — |
| `aiRunawayAgent`, `aiSlowResponse` | 데모 안의 쇼핑 AI 장애 | 범위 밖 |

## 3. 처음 검증할 순서 (가안)

1. `paymentFailure` 50% → payment/checkout 에러율 경보 → 서비스 AI 가 "payment Charge 실패" 를 근거와 함께 보고하는지
2. `paymentUnreachable` → "에러는 checkout, 원인은 payment 연결" 을 구분하는지
3. `productCatalogFailure` → "한 상품만" 을 찾아내는지 (전체 지표가 낮아 경보가 안 울릴 수도 있음, 확인 필요)
4. (통제) 플래그 모두 끔 → 10분 동안 경보 0건
