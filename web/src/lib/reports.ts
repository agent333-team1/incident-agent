// 조사 보고서·RunBook 서버(용우님, 이슈 #49)에서 받아 오는 것.
// 브라우저는 /reports-api/* 로 부르고 Next.js 가 보고서 서버로 넘겨준다 (next.config.ts).

const REPORTS_BASE = "/reports-api";

export type Verdict = "pass" | "fail" | "n/a" | "unverifiable";
export type GradeItem = { verdict: Verdict; detail: string };

export type ReportRun = {
  key: string;
  run_id: string;
  started_at: string;
  grade: Record<string, GradeItem> | null;
};

/** RunBook 카드 (보고서 서버가 조사에서 뽑아 저장한 "이런 증상이면 이게 원인" 메모) */
export type RunbookCard = {
  id: string;
  service: string;
  symptom: string;
  cause: string;
  resolution: string;
  source: string; // 이 메모를 처음 만든 조사 번호
  created_at: string;
  hits: string | number; // 같은 증상이 나온 횟수. 비슷한 조사는 새 메모를 만들지 않고 여기에 합친다
};

/**
 * 보고서 서버에 저장된 이 조사를 찾는다.
 * 서버를 다시 켜면 run-001 부터 다시 세서 같은 run_id 가 여러 번 있다.
 * 그래서 조사 첫 이벤트 시각과 가장 가까운 것(1분 안)을 고른다.
 */
export async function findReportRun(runId: string, firstEventAt: string): Promise<ReportRun | null> {
  const res = await fetch(`${REPORTS_BASE}/runs`, { cache: "no-store" });
  if (!res.ok) return null;
  const runs = (await res.json()) as ReportRun[];
  const at = new Date(firstEventAt).getTime();
  let best: ReportRun | null = null;
  let bestGap = 60_000;
  for (const r of runs) {
    if (r.run_id !== runId) continue;
    const gap = Math.abs(new Date(r.started_at).getTime() - at);
    if (gap <= bestGap) {
      best = r;
      bestGap = gap;
    }
  }
  return best;
}

/** 이 조사가 RunBook 에 저장됐으면 카드를, 아직이면 null (서버는 조사가 끝나고 5~10초 뒤에 저장한다) */
export async function savedRunbookCard(startedAt: string, runId: string): Promise<RunbookCard | null> {
  const res = await fetch(`${REPORTS_BASE}/runbook/run/${encodeURIComponent(startedAt)}/${encodeURIComponent(runId)}`, {
    cache: "no-store",
  });
  if (!res.ok) return null;
  return (await res.json()) as RunbookCard;
}
