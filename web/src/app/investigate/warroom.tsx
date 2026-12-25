"use client";

import { useEffect, useRef } from "react";
import {
  AGENT_LABEL,
  type AgentEvent,
  type AgentName,
  type AgentReport,
  CONFIDENCE_LABEL,
  type Confidence,
  hms,
} from "@/lib/agent";
import { easyWords, plainResult } from "@/lib/plainText";
import { ExampleBadge } from "@/components/ui";
import { useTypewriter } from "./typewriter";

type Speaker = "router" | AgentName | "commander" | "extra";

const AVATAR: Record<Speaker, { c: string; l: string; name: string }> = {
  router: { c: "bg-slate-900", l: "R", name: "Router" },
  service: { c: "bg-blue-500", l: "S", name: AGENT_LABEL.service },
  dependency: { c: "bg-violet-500", l: "D", name: AGENT_LABEL.dependency },
  infra: { c: "bg-emerald-500", l: "I", name: AGENT_LABEL.infra },
  commander: { c: "bg-slate-500", l: "지", name: "지휘관" },
  extra: { c: "bg-amber-500", l: "+", name: "추가 확인" },
};

type Line = { key: string; at: string; from: Speaker; text: string; example?: boolean };

/** 이벤트를 대화 한 줄로 바꾼다. 대화로 보여 줄 것이 없는 이벤트는 null */
function toLine(e: AgentEvent, tools: Map<string, string>): Line | null {
  const key = String(e.seq);
  switch (e.type) {
    case "router_decision":
      return { key, at: e.at, example: e.example, from: "router", text: `${e.severity}로 분류했어요. ${easyWords(e.thought)}` };
    case "tool_call":
      return { key, at: e.at, example: e.example, from: e.agent, text: easyWords(e.thought) };
    case "tool_result":
      return { key, at: e.at, example: e.example, from: e.agent, text: plainResult(tools.get(e.call_id) ?? "", e.summary, e.records) };
    case "agent_done":
      return { key, at: e.at, example: e.example, from: e.report.agent, text: `정리: ${easyWords(e.report.conclusion)}` };
    case "extra_check_started":
      return { key, at: e.at, example: e.example, from: "extra", text: `${e.title} 여부를 확인할게요.` };
    case "extra_check_done":
      return { key, at: e.at, example: e.example, from: "extra", text: e.summary };
    case "retry_requested":
      return { key, at: e.at, example: e.example, from: "commander", text: `${AGENT_LABEL[e.agent]}, 한 번 더 봐 주세요: ${easyWords(e.question)}` };
    case "analysis_done":
      return { key, at: e.at, example: e.example, from: "commander", text: `근거가 모였어요. 원인은 "${easyWords(e.diagnosis.cause)}"로 정리할게요.` };
    case "cause_uncertain":
      return { key, at: e.at, example: e.example, from: "commander", text: "재조사를 해도 근거가 부족해요. 원인을 지어내지 않고 사람에게 넘길게요." };
    default:
      return null;
  }
}

function Message({ m }: { m: Line }) {
  const n = useTypewriter(m.text, true, 18);
  const typing = n < m.text.length;
  const a = AVATAR[m.from];
  return (
    <div className="animate-fade-up flex gap-2.5">
      <span
        className={`mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] font-bold text-white ${a.c}`}
      >
        {a.l}
      </span>
      <div className="min-w-0">
        <p className="text-[11px] text-slate-400">
          <b className="font-semibold text-slate-600">{a.name}</b>{" "}
          <span className="tabular-nums">{hms(m.at)}</span> {m.example && <ExampleBadge />}
        </p>
        <p className="mt-0.5 rounded-lg bg-slate-50 px-3 py-2 text-[13px] leading-5 text-slate-800">
          {m.text.slice(0, n)}
          {typing && <span className="animate-pulse text-slate-400">▍</span>}
        </p>
      </div>
    </div>
  );
}

const WIDTH: Record<Confidence, number> = { high: 90, medium: 60, low: 30 };

export type Hypothesis = { cause: string; by: AgentName; confidence?: Confidence; reason?: string; example?: boolean };

type Reported = AgentReport & { example?: boolean };

/** 담당마다 가장 최근 보고에서 의심 원인과 배제한 원인을 모은다 */
function hypotheses(reports: Reported[]): Hypothesis[] {
  const latest = new Map(reports.map((r) => [r.agent, r]));
  const list: Hypothesis[] = [];
  for (const r of latest.values()) {
    for (const s of r.suspects) list.push({ cause: s.cause, by: r.agent, confidence: s.confidence, example: r.example });
    for (const x of r.ruled_out) list.push({ cause: x.cause, by: r.agent, reason: x.reason, example: r.example });
  }
  const order = (h: Hypothesis) => (h.confidence ? -WIDTH[h.confidence] : 0);
  return list.sort((a, b) => order(a) - order(b));
}

/** 원인 후보: 담당 보고가 올 때마다 순위가 바뀐다 */
export function CauseList({ events }: { events: AgentEvent[] }) {
  const reports = events.flatMap((e) => (e.type === "agent_done" ? [{ ...e.report, example: e.example }] : []));
  const rows = hypotheses(reports);
  if (rows.length === 0) return <p className="py-6 text-center text-sm text-slate-400">담당 보고를 기다리는 중…</p>;
  return (
    <ol className="space-y-3.5">
      {rows.map((r) => {
        const out = !r.confidence;
        const lead = r.confidence === "high";
        return (
          <li key={`${r.by}-${r.cause}`} className="animate-fade-up">
            <div className="flex items-start justify-between gap-3 text-sm">
              <span className={out ? "text-slate-400 line-through" : "font-medium text-slate-800"}>{easyWords(r.cause)}</span>
              <span
                className={`shrink-0 text-xs font-semibold ${out ? "text-slate-400" : lead ? "text-red-600" : "text-amber-600"}`}
              >
                {out ? "배제" : CONFIDENCE_LABEL[r.confidence!]}
              </span>
            </div>
            {out ? (
              <p className="mt-0.5 text-xs text-slate-400">
                {AGENT_LABEL[r.by]} · {easyWords(r.reason ?? "")} {r.example && <ExampleBadge />}
              </p>
            ) : (
              <>
                <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-100">
                  <div
                    className={`h-full rounded-full transition-[width] duration-700 ease-out ${lead ? "bg-red-500" : "bg-amber-500"}`}
                    style={{ width: `${WIDTH[r.confidence!]}%` }}
                  />
                </div>
                <p className="mt-1 text-[11px] text-slate-400">{AGENT_LABEL[r.by]} 보고 {r.example && <ExampleBadge />}</p>
              </>
            )}
          </li>
        );
      })}
    </ol>
  );
}

/** 가장 확신이 높은 원인 후보 하나 (요약 칸에 쓴다) */
export function topCause(events: AgentEvent[]): Hypothesis | undefined {
  const reports = events.flatMap((e) => (e.type === "agent_done" ? [{ ...e.report, example: e.example }] : []));
  return hypotheses(reports).find((h) => h.confidence);
}

export const CONFIDENCE_WIDTH = WIDTH;

/** 에이전트 대화: 담당끼리 주고받는 내용을 채팅처럼 보여 준다 */
export function Chat({ events }: { events: AgentEvent[] }) {
  const tools = new Map(events.flatMap((e) => (e.type === "tool_call" ? [[e.call_id, e.tool] as const] : [])));
  const lines = events.map((e) => toLine(e, tools)).filter((l): l is Line => l !== null);
  const finished = events.some((e) => e.type === "analysis_done" || e.type === "cause_uncertain");
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight, behavior: "smooth" });
  }, [lines.length]);

  return (
    <div ref={box} className="h-[260px] space-y-3.5 overflow-y-auto pr-1">
      {lines.length === 0 && <p className="pt-10 text-center text-sm text-slate-400">알림을 받았어요. 곧 시작합니다…</p>}
      {lines.map((m) => (
        <Message key={m.key} m={m} />
      ))}
      {!finished && lines.length > 0 && (
        <div className="flex items-center gap-1 pl-8">
          {[0, 150, 300].map((d) => (
            <span
              key={d}
              className="h-1 w-1 animate-bounce rounded-full bg-slate-400"
              style={{ animationDelay: `${d}ms` }}
            />
          ))}
        </div>
      )}
    </div>
  );
}
