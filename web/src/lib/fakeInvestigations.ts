// 조사 목록 창구(GET /investigations, 이슈 #12)가 서버에 생기기 전까지 보여 줄 예시.
// 서버가 404 를 줄 때만 쓴다. 창구가 생기면 이 파일은 지워도 된다.

import type { InvestigationSummary } from "./agent";

/** 지금 시각 기준으로 만들어서 늘 "최근" 조사처럼 보이게 한다 */
export function exampleInvestigations(now = Date.now()): InvestigationSummary[] {
  const ago = (min: number) => new Date(now - min * 60_000).toISOString();
  return [
    {
      run_id: "예시-1",
      alert: { source: "prometheus", service: "checkout", rule: "주문 실패율 > 5%", value: "18.6%", fired_at: ago(6) },
      started_at: ago(6),
      status: "waiting_approval",
      outcome: null,
      trigger: "watcher",
    },
    {
      run_id: "예시-2",
      alert: { source: "prometheus", service: "payment", rule: "응답 시간 p95 > 1500ms", value: "2340ms", fired_at: ago(2) },
      started_at: ago(2),
      status: "running",
      outcome: null,
      trigger: "watcher",
    },
    {
      run_id: "예시-3",
      alert: { source: "prometheus", service: "checkout", rule: "주문 실패율 > 5%", value: "12.1%", fired_at: ago(48) },
      started_at: ago(48),
      status: "finished",
      outcome: "recovered",
      trigger: "manual",
    },
    {
      run_id: "예시-4",
      alert: { source: "prometheus", service: "cart", rule: "에러율 > 5%", value: "7.4%", fired_at: ago(95) },
      started_at: ago(95),
      status: "finished",
      outcome: "uncertain",
      trigger: "watcher",
    },
  ];
}
