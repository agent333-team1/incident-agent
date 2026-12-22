// 장애 스위치 서버(agent/fault_switch.py, 이슈 #24)와 주고받는 데이터 모양.
// 브라우저는 같은 주소의 /fault-api 로 부르고, Next.js 가 장애 스위치 서버로 넘겨준다 (next.config.ts).

import { ApiError } from "./agent";

const FAULT_BASE = "/fault-api/faults";

/** 서버가 켠 장애를 자동으로 끄는 시간 (fault_switch.py 의 FAULT_AUTO_OFF_SEC 기본값) */
export const AUTO_OFF_SEC = 600;

export type Fault = { id: string; name: string; active: boolean; on_at: string | null };

/** 버튼에 붙이는 설명 (이슈 #24 의 표). 서버 목록에는 이름만 있다 */
export const FAULT_EFFECT: Record<string, string> = {
  "payment-failure": "결제 절반이 실패",
  "payment-unreachable": "주문 서비스가 결제 서버에 못 붙음",
  "payment-down": "결제 서버 파드 0개",
  "product-catalog-lock": "상품 조회가 느려짐",
  "product-catalog-failure": "상품 조회가 실패",
  "cart-failure": "장바구니 비우기 일부 실패",
  "ad-failure": "광고 요청 실패",
  "recommendation-cache": "추천 서비스 메모리 증가, 재시작",
  "kafka-queue": "주문 처리가 느려짐",
  "kafka-consumer-dead": "주문 후처리가 멈춤 (에러는 안 보임)",
  "traffic-flood": "요청 3.5배 (에러는 없음)",
  "db-down": "DB 파드 0개, 여러 서비스 에러",
};

/** 팀 장비에서는 켜도 장애가 나지 않는 것 (이슈 #24) */
export const NO_EFFECT = new Set(["product-catalog-failure"]);

async function call<T>(path: string, method: "GET" | "POST"): Promise<T> {
  const res = await fetch(`${FAULT_BASE}${path}`, { method, cache: "no-store" });
  if (!res.ok) {
    const detail = await res.json().then((d) => d?.detail, () => undefined);
    throw new ApiError(res.status, typeof detail === "string" ? detail : `장애 스위치 서버 요청 실패 (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export const listFaults = () => call<Fault[]>("", "GET");

/** run_id 는 서버가 함께 시작시킨 조사 번호. 조사를 시작하지 못했거나 이미 켜져 있던 장애면 null */
export const turnOnFault = (id: string) =>
  call<{ id: string; active: true; on_at: string; run_id?: string | null }>(`/${encodeURIComponent(id)}/on`, "POST");

export const turnOffFault = (id: string) => call<{ id: string; active: false }>(`/${encodeURIComponent(id)}/off`, "POST");

export const resetFaults = () => call<{ active: string[] }>("/reset", "POST");
