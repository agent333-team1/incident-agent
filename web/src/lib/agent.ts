// 에이전트 서버(FastAPI)와 주고받는 데이터 모양.
// 원본은 agent/schemas.py 이고 설명은 docs/events.md 에 있다. 모양이 바뀌면 이 파일도 같이 고친다.

export type AgentName = "service" | "dependency" | "infra";
export type FoundBy = AgentName | "extra";
export type Confidence = "high" | "medium" | "low";
export type Severity = "P1" | "P2" | "P3" | "P4";

export type AgentRecord = {
  id: string;
  source: string;
  at: string;
  summary: string;
  raw: Record<string, unknown>;
};

export type Chart =
  | { kind: "ratio"; parts: { label: string; pct: number }[] }
  | { kind: "gauge"; label: string; value: number; warn: number }
  | { kind: "log"; lines: string[] }
  | { kind: "spark"; label: string; points: number[] }
  | { kind: "deploy"; label: string; at: string };

export type Suspect = { cause: string; confidence: Confidence; evidence_ids: string[] };
export type RuledOut = { cause: string; reason: string; evidence_ids: string[] };
export type RuledOutBy = RuledOut & { found_by: FoundBy };

export type AgentReport = {
  agent: AgentName;
  conclusion: string;
  suspects: Suspect[];
  ruled_out: RuledOut[];
  unknowns: string[];
};

export type TimelineItem = {
  at: string;
  text: string;
  role: "cause" | "symptom" | "unrelated" | "action";
  evidence_id: string | null;
};

export type Diagnosis = {
  cause: string;
  target: string;
  confidence: Confidence;
  evidence_ids: string[];
  chain: string[];
  timeline: TimelineItem[];
  ruled_out: RuledOutBy[];
  checks: { name: string; passed: boolean }[];
};

export type Candidate = { cause: string; support: string; against: string; ruled_out: boolean };
export type Retry = { round: number; agent: AgentName; question: string; answer: string };
export type Plan = { title: string; effect: string; risk: string; undo: string; reason: string };

export type MetricChange = {
  name: string;
  unit: string;
  before: number;
  after: number;
  limit: number;
  points: number[];
  applied_index: number | null;
};

export type Report = {
  title: string;
  summary: string;
  timeline: TimelineItem[];
  cause: string | null;
  evidence_ids: string[];
  ruled_out: RuledOutBy[];
  action: string;
  result: string;
  tool_calls: number;
  retries: number;
};

export type Alert = { source: string; service: string; rule: string; value: string; fired_at: string };

export type PastIncident = { id: string; title: string; symptom: string; cause: string; fix: string };

/** example 이 true 면 실제 조사 결과가 아니라 서버에 미리 써 둔 예시다 (agent/fake.py) */
type Base = { seq: number; run_id: string; at: string; example?: boolean };

export type AgentEvent = Base &
  (
    | { type: "alert_received"; alert: Alert }
    | {
        type: "router_decision";
        severity: Severity;
        route: "investigate" | "memo_only";
        agents: AgentName[];
        scope: { start: string; end: string; targets: string[] };
        thought: string;
        similar_incidents: PastIncident[];
      }
    | { type: "agent_started"; agent: AgentName; round: number }
    | { type: "tool_call"; agent: AgentName; call_id: string; thought: string; tool: string; args: Record<string, unknown> }
    | { type: "tool_result"; agent: AgentName; call_id: string; summary: string; records: AgentRecord[]; chart: Chart | null }
    | { type: "agent_done"; report: AgentReport }
    | { type: "extra_check_started"; check_id: string; title: string }
    | { type: "extra_check_done"; check_id: string; summary: string; records: AgentRecord[] }
    | { type: "retry_requested"; round: number; agent: AgentName; question: string }
    | { type: "analysis_done"; diagnosis: Diagnosis; retries: Retry[] }
    | { type: "cause_uncertain"; candidates: Candidate[]; retries: Retry[] }
    | { type: "approval_requested"; round: 1 | 2; plan: Plan; other_options: string[] }
    | { type: "approval_decided"; round: 1 | 2; decision: "approved" | "rejected"; reason: string }
    | { type: "recovery_checked"; recovered: boolean; log: { at: string; text: string }[]; metrics: MetricChange[] }
    | { type: "report_ready"; report: Report }
    | { type: "finished"; outcome: "recovered" | "manual" | "uncertain" | "failed"; message: string }
  );

export type EventOf<T extends AgentEvent["type"]> = Extract<AgentEvent, { type: T }>;

// ---- 화면에 쓰는 이름 ----

export const AGENT_LABEL: Record<AgentName, string> = {
  service: "서비스 담당",
  dependency: "의존성 담당",
  infra: "인프라 담당",
};

export const FOUND_BY_LABEL: Record<FoundBy, string> = { ...AGENT_LABEL, extra: "추가 확인" };

export const CONFIDENCE_LABEL: Record<Confidence, string> = { high: "높음", medium: "중간", low: "낮음" };

// ---- 창구 3개 ----
// 브라우저는 같은 주소의 /agent-api 로 부르고, Next.js 가 에이전트 서버로 넘겨준다 (next.config.ts).

export const API_BASE = "/agent-api";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await res.json().then((d) => d?.detail, () => undefined);
    throw new ApiError(res.status, typeof detail === "string" ? detail : `요청 실패 (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export type StartRequest = { alert?: Alert; fake?: "found" | "uncertain" };

export function startInvestigation(req: StartRequest) {
  return post<{ run_id: string; status_url: string }>("/investigate", req);
}

export function sendApproval(runId: string, round: 1 | 2, decision: "approved" | "rejected", reason = "") {
  return post<{ status: string }>(`/approve/${encodeURIComponent(runId)}`, { round, decision, reason });
}

export function statusUrl(runId: string) {
  return `${API_BASE}/status/${encodeURIComponent(runId)}`;
}

// ---- 조사 목록 ----
// 감시 프로그램(#10)이 자동으로 시작한 조사도 화면에서 보려고 이슈 #12 에서 요청한 창구.
// 아직 서버에 없어서, 서버가 404 를 주면 예시 목록(fakeInvestigations.ts)을 대신 보여 준다.
// 창구가 생기면 이 파일은 고치지 않아도 진짜 목록으로 바뀐다.

export type InvestigationStatus = "running" | "waiting_approval" | "finished";
export type Outcome = EventOf<"finished">["outcome"];

export type InvestigationSummary = {
  run_id: string;
  alert: Alert;
  started_at: string;
  status: InvestigationStatus;
  outcome: Outcome | null;
  /** 누가 시작했는지. 서버에 아직 없는 칸이라 비어 있을 수 있다 (이슈 #12 의 선택 요청) */
  trigger?: "manual" | "watcher";
};

export async function listInvestigations(): Promise<{ items: InvestigationSummary[]; example: boolean }> {
  const res = await fetch(`${API_BASE}/investigations`, { cache: "no-store" });
  if (res.status === 404 || res.status === 405) {
    const { exampleInvestigations } = await import("./fakeInvestigations");
    return { items: exampleInvestigations(), example: true };
  }
  if (!res.ok) throw new ApiError(res.status, `조사 목록을 불러오지 못했어요 (${res.status})`);
  return { items: (await res.json()) as InvestigationSummary[], example: false };
}

// ---- 시각 표시 ----

/** "2026-12-17T14:07:00+09:00" → "14:07" (보는 사람의 시간대) */
export function hm(iso: string) {
  return new Date(iso).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false });
}

/** "2026-12-17T14:07:00+09:00" → "12월 17일" (보는 사람의 시간대) */
export function md(iso: string) {
  return new Date(iso).toLocaleDateString("ko-KR", { month: "long", day: "numeric" });
}

/** "2026-12-17T14:07:06+09:00" → "14:07:06" */
export function hms(iso: string) {
  return new Date(iso).toLocaleTimeString("ko-KR", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

/** 지금까지 도구가 돌려준 기록을 id 로 찾을 수 있게 모은다 (근거 JSON 보기에 쓴다) */
export function collectRecords(events: AgentEvent[]) {
  const map = new Map<string, AgentRecord>();
  for (const e of events) {
    if (e.type === "tool_result" || e.type === "extra_check_done") {
      for (const r of e.records) map.set(r.id, r);
    }
  }
  return map;
}

/** 예시(example) 이벤트에 실려 온 기록의 id. 근거 옆에 "예시" 를 붙일 때 쓴다 */
export function exampleRecordIds(events: AgentEvent[]) {
  return new Set(
    events.flatMap((e) => (e.example && (e.type === "tool_result" || e.type === "extra_check_done") ? e.records.map((r) => r.id) : [])),
  );
}

/** 답이 예시인 재조사 회차 (1, 2) */
export function exampleRounds(events: AgentEvent[]) {
  return new Set(events.flatMap((e) => (e.example && e.type === "agent_started" && e.round > 0 ? [e.round] : [])));
}

/** 이 조사에서 예시로 채워진 것들의 이름. 하나도 없으면 빈 배열 */
export function exampleParts(events: AgentEvent[]) {
  const parts = new Set<string>();
  for (const e of events) {
    if (!e.example) continue;
    if (e.type === "alert_received") parts.add("알림");
    else if (e.type === "router_decision") parts.add("Router 판단").add("비슷한 과거 장애");
    else if (e.type === "agent_started") parts.add(e.round > 0 ? `재조사 ${e.round}회 답` : AGENT_LABEL[e.agent]);
    else if (e.type === "extra_check_started") parts.add("추가 확인");
    else if (e.type === "analysis_done" || e.type === "cause_uncertain") parts.add("지휘관 결론");
    else if (e.type === "approval_requested") parts.add("복구안");
    else if (e.type === "recovery_checked") parts.add("복구 실행과 지표");
  }
  return [...parts];
}
