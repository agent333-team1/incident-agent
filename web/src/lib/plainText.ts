// 조사 기록을 처음 보는 사람도 읽을 수 있는 문장으로 바꾼다. 원문은 화면에서 펼치면 그대로 보인다.
// 기록에 있는 숫자만 옮긴다. 정상·이상 같은 판단은 하지 않고, 확인하지 못한 것은 못 했다고 쓴다.
// 모양이 예상과 다르면 원문을 그대로 돌려준다.

import type { AgentRecord } from "./agent";
import { serviceText } from "./alertText";

type Raw = Record<string, unknown>;

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const num = (v: number) => (Math.abs(v) >= 10 ? Math.round(v).toLocaleString("ko-KR") : String(Math.round(v * 100) / 100));
const time = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)}초` : `${num(ms)}ms`);

/** 파드 이름 "kafka-7497cc85c6-n229z" → "주문 전달 큐 (kafka)" */
function podText(pod: string) {
  return serviceText(pod.replace(/-[a-z0-9]{8,10}-[a-z0-9]{5}$/, "").replace(/-(?=[a-z0-9]*\d)(?:[a-z0-9]{5}|[a-z0-9]{8,10})$/, ""));
}

function values(raw: Raw): number[] {
  return Array.isArray(raw.points) ? raw.points.map((p) => (Array.isArray(p) ? p[1] : null)).filter(isNum) : [];
}

// ---- 도구별 문장. 만들 수 없으면 null ----

function serverText(r: AgentRecord): string | null {
  const { raw } = r;
  if (Array.isArray(raw.deployments)) return `서버 ${raw.deployments.length}종류는 개수 변화 없이 켜져 있어요`;
  if (typeof raw.deployment === "string" && isNum(raw.available_first) && isNum(raw.available_last)) {
    const name = serviceText(raw.deployment);
    const { available_first: first, available_last: last } = raw;
    const low = Math.min(first, last, ...values(raw));
    if (last === 0) return first === 0 ? `${name} 서버가 꺼져 있어요` : `${name} 서버가 꺼졌어요 (${first}개 → 0개)`;
    if (first === 0) return `${name} 서버가 꺼져 있다가 켜졌어요`;
    if (low === 0) return `${name} 서버가 한때 꺼졌다가 다시 켜졌어요`;
    if (first !== last) return `${name} 서버가 ${first}개에서 ${last}개로 바뀌었어요`;
    if (low < last) return `${name} 서버가 한때 ${low}개까지 줄었다가 돌아왔어요`;
    return `${name} 서버는 계속 켜져 있었어요`;
  }
  if (typeof raw.pod === "string" && isNum(raw.restart_count) && typeof raw.phase === "string") {
    const state = raw.phase === "Running" ? "실행 중" : `상태가 ${raw.phase}`;
    return `${podText(raw.pod)} 서버는 ${state}이고, 지금까지 ${raw.restart_count}번 재시작했어요`;
  }
  return null;
}

function serversText(records: AgentRecord[], summary: string): string | null {
  const lines = records.map(serverText);
  if (lines.some((l) => l === null)) return null;
  const missed = /재시작 횟수는 조회하지 못했다|재시작 횟수 기록이 없어/.test(summary) ? ". 재시작했는지는 확인하지 못했어요" : "";
  return lines.slice(0, 3).join(". ") + (lines.length > 3 ? `. 그 밖에 ${lines.length - 3}건이 더 있어요` : "") + missed;
}

function usageText(r: AgentRecord): string | null {
  const { raw } = r;
  const all = values(raw);
  if (all.length === 0 || (raw.metric !== "memory" && raw.metric !== "cpu")) return null;
  const what = raw.metric === "memory" ? "메모리" : "CPU";
  const [first, last, peak] = [all[0], all[all.length - 1], Math.max(...all)];
  const flow = (show: (v: number) => string) => `최고 ${show(peak)} (처음 ${show(first)}, 마지막 ${show(last)})`;
  if (raw.target === "node") return `전체 장비의 ${what} 사용률: ${flow((v) => `${Math.round(v)}%`)}`;
  if (typeof raw.pod !== "string") return null;
  const name = podText(raw.pod);
  const { limit } = raw;
  if (isNum(limit) && limit > 0) return `${name}: 쓸 수 있는 ${what} 한도의 ${flow((v) => `${Math.round((100 * v) / limit)}%`)}`;
  // CPU 단위 m 은 코어 하나의 1/1000 이다
  if (raw.unit === "m") return `${name}: CPU 코어 하나의 ${flow((v) => `${num(v / 10)}%`)}. 한도는 기록에 없어요`;
  return `${name}: ${what} ${flow((v) => `${num(v)}${raw.unit}`)}. 한도는 기록에 없어요`;
}

function usagesText(records: AgentRecord[]): string | null {
  const first = records[0] && usageText(records[0]);
  if (!first) return null;
  return records.length > 1 && isNum(records[0].raw.limit) ? `한도에 가장 가까운 서버부터 봤어요. ${first}` : first;
}

const EVENT_LABEL: Record<string, string> = {
  Killing: "서버를 끔",
  ScalingReplicaSet: "서버 개수를 바꿈",
  SuccessfulCreate: "서버를 새로 만듦",
  SuccessfulDelete: "서버를 지움",
  Scheduled: "서버를 띄울 자리를 정함",
  Pulling: "실행 파일을 받는 중",
  Pulled: "실행 파일을 준비함",
  Created: "서버를 만듦",
  Started: "서버를 시작함",
  BackOff: "시작에 실패해 기다리는 중",
  Unhealthy: "상태 점검 실패",
  ProbeWarning: "상태 점검 경고",
  FailedScheduling: "서버를 띄울 자리가 없음",
};

function eventText(r: AgentRecord): string | null {
  const { object_name: name, reason } = r.raw;
  if (typeof name !== "string" || typeof reason !== "string") return null;
  return `${podText(name)} ${Object.hasOwn(EVENT_LABEL, reason) ? EVENT_LABEL[reason] : reason}`;
}

function eventsText(records: AgentRecord[]): string | null {
  const lines = records.map(eventText);
  if (lines.some((l) => l === null)) return null;
  const kinds = [...new Set(lines)];
  return `서버에 있었던 일 ${records.length}건을 찾았어요: ${kinds.slice(0, 3).join(", ")}${kinds.length > 3 ? ` 외 ${kinds.length - 3}가지` : ""}`;
}

function traceText(r: AgentRecord): string | null {
  const { raw } = r;
  if (!isNum(raw.duration_ms) || !isNum(raw.error_span_count)) return null;
  const errors = Object.keys((raw.error_services as object | null) ?? {});
  const names = errors.slice(0, 3).map(serviceText).join(", ") + (errors.length > 3 ? ` 외 ${errors.length - 3}곳` : "");
  const result = raw.error_span_count === 0 ? "에러 기록은 없어요" : errors.length ? `에러가 기록된 곳: ${names}` : "에러 기록이 있어요";
  return `요청 하나가 끝나기까지 ${time(raw.duration_ms)} 걸렸어요. ${result}`;
}

function tracesText(records: AgentRecord[], summary: string): string | null {
  const m = /^(\S+) 트레이스 (\d+)건 \(오류 있는 트레이스 (\d+)건\)/.exec(summary);
  if (!m) return null;
  const took = records.map((r) => (isNum(r.raw.error_span_count) ? r.raw.duration_ms : null)).filter(isNum);
  const slow = took.length ? `. 가져온 것 중 가장 오래 걸린 요청은 ${time(Math.max(...took))}예요` : "";
  return `${serviceText(m[1])} 쪽 요청 ${m[2]}건을 봤어요. ${m[3] === "0" ? "에러가 난 요청은 없어요" : `그중 ${m[3]}건에서 에러가 났어요`}${slow}`;
}

function logsText(summary: string): string | null {
  const m = /^(\S+) 로그 (\d+)건/.exec(summary);
  if (!m) return null;
  const errors = /\berror (\d+)/.exec(summary);
  return `${serviceText(m[1])} 로그 ${m[2]}건을 봤어요${errors ? `. 그중 에러가 ${errors[1]}건이에요` : ""}`;
}

type Series = { name: string; first: number; min: number; max: number; ms: boolean; what: string };

function series(r: AgentRecord): Series | null {
  const stats = r.raw.stats as Raw | undefined;
  const labels = r.raw.labels as Record<string, string> | undefined;
  const query = r.raw.query;
  if (!stats || !labels || typeof query !== "string" || !isNum(stats.first) || !isNum(stats.min) || !isNum(stats.max)) return null;
  const ms = query.includes("histogram_quantile") && query.includes("duration_milliseconds");
  const service = labels.service_name ?? /service_name="([^"]+)"/.exec(query)?.[1];
  const name = [service && serviceText(service), labels.span_name, labels.status_code === "STATUS_CODE_ERROR" && "에러"].filter(Boolean).join(" · ")
    || /[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?=[{[])/.exec(query)?.[0]
    || /^metric-(?!query-)(.+)-\d{4}-[0-9a-f]+$/.exec(r.id)?.[1].replace(/-/g, " ") || "전체";
  return { name, first: stats.first, min: stats.min, max: stats.max, ms, what: ms ? "응답 시간" : "지표" };
}

const swing = (x: Series) => (x.max - x.min) / Math.max(Math.abs(x.first), 1e-9);

function seriesText(x: Series): string {
  const show = x.ms ? time : num;
  if (x.min === x.max) return `${x.name} (계속 ${show(x.first)})`;
  return `${x.name} (처음 ${show(x.first)}, 최저 ${show(x.min)}, 최고 ${show(x.max)})`;
}

function rangeText(records: AgentRecord[]): string | null {
  const rows = records.map(series);
  const known = rows.filter((x) => x !== null);
  if (records.every((r) => r.raw.labels) && known.length !== rows.length) {
    return `시간에 따른 지표 변화를 ${records.length}개 항목에서 봤어요`;
  }
  if (known.length === 0 || known.length !== rows.length) return null;
  const most = known.reduce((a, b) => (swing(b) > swing(a) ? b : a));
  return known.length === 1
    ? `시간에 따른 ${most.what} 변화를 봤어요: ${seriesText(most)}`
    : `시간에 따른 ${most.what} 변화를 ${known.length}개 항목에서 봤어요. 변화 폭이 가장 큰 항목: ${seriesText(most)}`;
}

/** 도구 결과 한 건을 쉬운 문장으로 */
export function plainResult(tool: string, summary: string, records: AgentRecord[]): string {
  if (records.length === 0) {
    if (/조회하지 못했다/.test(summary)) return "기록 저장소에서 답을 받지 못해 확인하지 못했어요";
    if (/정상이라는 뜻이 아니|결과 없음/.test(summary)) return "맞는 기록을 찾지 못했어요. 정상이라는 뜻이 아니라 확인하지 못했다는 뜻이에요";
    return recordWords(summary);
  }
  const text =
    tool === "get_pod_status" ? serversText(records, summary)
    : tool === "get_metrics" ? usagesText(records)
    : tool === "get_pod_events" ? eventsText(records)
    : tool === "search_traces" ? tracesText(records, summary)
    : tool === "get_trace" ? traceText(records[0])
    : tool === "get_logs" ? logsText(summary)
    : tool === "query_range" ? rangeText(records)
    : tool === "query_instant" && records.every((r) => r.raw.labels) ? `한 시점의 지표 값 ${records.length}개를 확인했어요`
    : null;
  return text ?? recordWords(summary);
}

/** 근거 기록 하나를 쉬운 문장으로 */
export function plainRecord(r: AgentRecord): string {
  const one = series(r);
  if (!one && r.raw.labels && isNum(r.raw.value)) return `한 시점의 지표 값: ${num(r.raw.value)}`;
  return serverText(r) ?? usageText(r) ?? eventText(r) ?? traceText(r) ?? (one && `${one.what} 변화: ${seriesText(one)}`) ?? recordWords(r.summary);
}

// ---- AI 가 쓴 문장의 어려운 말 ----

const WORDS: [RegExp, string][] = [
  [/span_p95_latency/g, "응답 느림"],
  [/span_error_ratio/g, "에러 비율"],
  [/\bp95 ?(?:응답 ?시간|지연 ?시간)/g, "느린 쪽 응답 시간"],
  [/\bp95(?![\w])/g, "느린 쪽 응답 시간"],
  [/트레이스/g, "요청 기록"],
  [/스팬/g, "처리 단계"],
  [/파드/g, "서버"],
  [/노드/g, "장비"],
];

// AI 가 쓴 문장에서만 바꾸는 말. 근거 기록(로그·요청 기록 원문)은 증거라서 이 말들을 그대로 둔다
const PROSE_WORDS: [RegExp, string][] = [
  [/PlaceOrder/g, "주문 처리"],
  [/Charge 요청/g, "결제 요청"],
  [/(?<!\.)loyalty_level=gold/g, "골드 등급 고객"],
  [/connection refused/g, "연결 거부"],
];

// 바꾼 말의 받침에 맞춰 바로 뒤의 조사를 고친다: [받침 있을 때, 없을 때]
const JOSA: [string, string][] = [["을", "를"], ["은", "는"], ["이", "가"], ["과", "와"], ["으로", "로"]];

function fixJosa(word: string, after: string): string {
  const code = word.charCodeAt(word.length - 1);
  if (code < 0xac00 || code > 0xd7a3) return after;
  const jong = (code - 0xac00) % 28;
  for (const pair of JOSA) {
    if (pair.includes(after)) return pair[jong === 0 || (jong === 8 && pair[0] === "으로") ? 1 : 0];
  }
  return after;
}

function replaceWords(text: string, words: [RegExp, string][]): string {
  let out = text.replace(/ ?\((?:(?:metric-query|trace|k8s|log)-[\w-]+(?:, ?)?)+\)/g, "");
  for (const [pattern, word] of words) {
    out = out.replace(new RegExp(`${pattern.source}(으로|[을를은는이가과와로])?(?![가-힣])|${pattern.source}`, "g"), (_, josa?: string) =>
      word + (josa ? fixJosa(word, josa) : ""),
    );
  }
  return out;
}

/** AI 가 쓴 문장: 근거 번호를 빼고, 전문 용어를 쉬운 말로 바꾼다 */
export function easyWords(text: string): string {
  return replaceWords(text, [...WORDS, ...PROSE_WORDS]);
}

/** 근거 기록 요약: 자주 나오는 용어만 바꾸고 로그 문구는 원문 그대로 둔다 */
function recordWords(text: string): string {
  return replaceWords(text, WORDS);
}
