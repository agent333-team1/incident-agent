// AI 는 기록의 시각(UTC)을 그대로 문장에 쓴다. 화면의 다른 시각과 맞게 보는 사람의 시간대로 바꾼다.
// 숫자를 AI 가 직접 계산하면 틀릴 수 있어서 화면에서 바꾼다.

import type { AgentEvent } from "./agent";
import { easyWords } from "./plainText";

const TIME =
  /(?<![\d:.-])(?:(\d{4}-)?(\d{2})-(\d{2})([T ]))?([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d)(?:\.\d+)?)?(?: ?(?:\(UTC\)|UTC|Z)(?![A-Za-z]))?(?![\d:])/g;

const two = (n: number) => String(n).padStart(2, "0");

/** 문장 속 UTC 시각을 보는 사람의 시간대로. base 는 날짜가 없는 시각의 날짜로 쓸 조사 시각 */
export function toLocalTimes(text: string, base: string): string {
  const day = new Date(base);
  return text
    .replace(TIME, (_, year, month, date, sep, h, m, s) => {
      const at = new Date(
        Date.UTC(
          year ? Number(year.slice(0, 4)) : day.getUTCFullYear(),
          month ? Number(month) - 1 : day.getUTCMonth(),
          date ? Number(date) : day.getUTCDate(),
          Number(h),
          Number(m),
          Number(s ?? 0),
        ),
      );
      const head = month ? `${year ? `${at.getFullYear()}-` : ""}${two(at.getMonth() + 1)}-${two(at.getDate())}${sep === "T" ? " " : sep}` : "";
      return `${head}${two(at.getHours())}:${two(at.getMinutes())}${s ? `:${two(at.getSeconds())}` : ""}`;
    })
    .replace(/ ?\(UTC\)/g, "");
}

/** AI 가 쓴 문장이 든 칸만 바꾼다: 시각은 보는 사람의 시간대로, 전문 용어는 쉬운 말로.
 *  기록 원문(summary, records)과 예시 값은 그대로 둔다 */
export function localizeEvent(e: AgentEvent): AgentEvent {
  const t = (text: string) => easyWords(toLocalTimes(text, e.at));
  // 복구 확인은 아직 예시(데모)지만, 실행 기록에 AI 가 쓴 복구안 제목이 그대로 들어온다
  if (e.type === "recovery_checked") return { ...e, log: e.log.map((l) => ({ ...l, text: t(l.text) })) };
  if (e.example) return e;
  switch (e.type) {
    case "tool_call":
      return { ...e, thought: t(e.thought) };
    case "agent_done":
      return {
        ...e,
        report: {
          ...e.report,
          conclusion: t(e.report.conclusion),
          suspects: e.report.suspects.map((x) => ({ ...x, cause: t(x.cause) })),
          ruled_out: e.report.ruled_out.map((x) => ({ ...x, cause: t(x.cause), reason: t(x.reason) })),
          unknowns: e.report.unknowns.map(t),
        },
      };
    case "retry_requested":
      return { ...e, question: t(e.question) };
    case "analysis_done":
      return {
        ...e,
        diagnosis: {
          ...e.diagnosis,
          cause: t(e.diagnosis.cause),
          chain: e.diagnosis.chain.map(t),
          timeline: e.diagnosis.timeline.map((x) => ({ ...x, text: t(x.text) })),
          ruled_out: e.diagnosis.ruled_out.map((x) => ({ ...x, cause: t(x.cause), reason: t(x.reason) })),
        },
        retries: e.retries.map((x) => ({ ...x, question: t(x.question), answer: t(x.answer) })),
      };
    case "cause_uncertain":
      return {
        ...e,
        candidates: e.candidates.map((x) => ({ ...x, cause: t(x.cause), support: t(x.support), against: t(x.against) })),
        retries: e.retries.map((x) => ({ ...x, question: t(x.question), answer: t(x.answer) })),
      };
    case "approval_requested":
      return {
        ...e,
        plan: { title: t(e.plan.title), effect: t(e.plan.effect), risk: t(e.plan.risk), undo: t(e.plan.undo), reason: t(e.plan.reason) },
        other_options: e.other_options.map(t),
      };
    case "report_ready":
      return {
        ...e,
        report: {
          ...e.report,
          title: t(e.report.title),
          summary: t(e.report.summary),
          action: t(e.report.action),
          cause: e.report.cause && t(e.report.cause),
          timeline: e.report.timeline.map((x) => ({ ...x, text: t(x.text) })),
          ruled_out: e.report.ruled_out.map((x) => ({ ...x, cause: t(x.cause), reason: t(x.reason) })),
        },
      };
    default:
      return e;
  }
}
