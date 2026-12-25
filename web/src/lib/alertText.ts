// 알림을 처음 보는 사람도 알아볼 수 있는 말로 바꾼다. 서버가 주는 값은 그대로 두고 화면에서만 바꾼다.
// 표에 없는 이름은 서버가 준 그대로 보여 준다.

type AlertLike = { source: string; service: string; rule: string; value: string };

const SERVICE_LABEL: Record<string, string> = {
  frontend: "쇼핑몰 화면",
  "frontend-proxy": "쇼핑몰 접속 입구",
  "frontend-web": "쇼핑몰 화면(브라우저)",
  checkout: "주문 처리",
  payment: "결제",
  cart: "장바구니",
  "product-catalog": "상품 정보",
  "product-reviews": "상품 후기",
  recommendation: "상품 추천",
  shipping: "배송",
  quote: "배송비 계산",
  currency: "환율 계산",
  email: "주문 확인 메일",
  ad: "광고",
  accounting: "주문 회계 기록",
  "fraud-detection": "이상 거래 확인",
  "image-provider": "상품 이미지",
  "load-generator": "가상 고객 접속",
  flagd: "기능 스위치",
  kafka: "주문 전달 큐",
  "astronomy-db": "데이터베이스",
};

const RULE_LABEL: Record<string, string> = {
  span_error_ratio: "에러 비율 높음",
  span_p95_latency: "응답 느림",
};

/** "주문 처리 (checkout)" */
export function serviceText(service: string): string {
  const label = Object.hasOwn(SERVICE_LABEL, service) ? SERVICE_LABEL[service] : undefined;
  return label ? `${label} (${service})` : service;
}

/** what 은 무슨 일인지, value 는 측정값. 사람이 시작한 조사는 측정값이 없어 value 가 빈 문자열이다 */
export function alertText(alert: AlertLike): { service: string; what: string; value: string } {
  const service = serviceText(alert.service);
  if (alert.rule === "manual") {
    return { service, what: alert.value === "장애 UI 조사 요청" ? "장애 버튼으로 시작" : alert.value, value: "" };
  }
  const what = Object.hasOwn(RULE_LABEL, alert.rule) ? RULE_LABEL[alert.rule] : alert.rule;
  const ms = alert.rule === "span_p95_latency" ? /^(\d+)ms$/.exec(alert.value) : null;
  const value = ms && Number(ms[1]) >= 1000 ? `${(Number(ms[1]) / 1000).toFixed(1)}초` : alert.value;
  return { service, what, value };
}
