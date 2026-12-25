"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowRight, Check, ChevronDown, Loader2 } from "lucide-react";
import { ExampleNotice, NoRun, RunTitle, Waiting } from "@/components/RunState";
import { TriggerTag } from "@/components/TriggerTag";
import { ExampleBadge } from "@/components/ui";
import {
  AGENT_LABEL,
  type AgentEvent,
  type AgentName,
  type AgentRecord,
  type Chart,
  CONFIDENCE_LABEL,
  hm,
  hms,
  md,
} from "@/lib/agent";
import { alertText, serviceText } from "@/lib/alertText";
import { easyWords, plainResult } from "@/lib/plainText";
import { useRun } from "@/lib/run";
import { ResultViz } from "./viz";
import { CauseList, Chat, CONFIDENCE_WIDTH, topCause } from "./warroom";

/*
 * 조사 화면 (#21). 대시보드 형태:
 *   맨 위 요약 칸 4개(알림 · 진행 · 유력 원인 · 담당)
 *   왼쪽 "조사 흐름": 세 담당이 한 일을 시간 순서로 한 줄에 섞어서 보여 준다 (동시에 조사하는 게 보이게)
 *   오른쪽: 원인 후보 · 지휘관 · 에이전트 대화
 *   아래: Router 판단과 비슷한 과거 장애
 */

type Status = "대기" | "조사 중…" | "완료";
type Who = AgentName | "router" | "commander" | "extra";

const ALL_AGENTS: AgentName[] = ["service", "dependency", "infra"];

const COLOR: Record<Who, { dot: string; text: string; chip: string; name: string }> = {
  service: { dot: "bg-blue-500", text: "text-blue-700", chip: "bg-blue-50 text-blue-700", name: "서비스" },
  dependency: { dot: "bg-violet-500", text: "text-violet-700", chip: "bg-violet-50 text-violet-700", name: "의존성" },
  infra: { dot: "bg-emerald-500", text: "text-emerald-700", chip: "bg-emerald-50 text-emerald-700", name: "인프라" },
  router: { dot: "bg-slate-900", text: "text-slate-900", chip: "bg-slate-100 text-slate-700", name: "Router" },
  commander: { dot: "bg-slate-500", text: "text-slate-700", chip: "bg-slate-100 text-slate-700", name: "지휘관" },
  extra: { dot: "bg-amber-500", text: "text-amber-700", chip: "bg-amber-50 text-amber-700", name: "추가 확인" },
};

/** text 는 쉬운 문장, summary 는 서버가 준 원문 */
type Result = { text: string; summary: string; records: AgentRecord[]; chart: Chart | null };

/** 조사 흐름의 한 줄 */
type Item = { example?: boolean } & (
  | { kind: "router"; key: string; at: string; who: "router"; text: string }
  | { kind: "step"; key: string; at: string; who: AgentName; thought: string; name: string; tool: string; result?: Result }
  | { kind: "extra"; key: string; at: string; who: "extra"; title: string; summary?: string }
  | { kind: "done"; key: string; at: string; who: AgentName; conclusion: string; unknowns: string[] }
  | { kind: "retry"; key: string; at: string; who: "commander"; agent: AgentName; round: number; question: string }
  | { kind: "verdict"; key: string; at: string; who: "commander"; text: string; uncertain: boolean }
);

/** 전체 보기에서 묶는 단계: 분류 → 조사 → 정리·결론 */
const PHASES = [
  { id: "route", label: "분류", hint: "Router가 알림을 읽고 담당을 고름" },
  { id: "look", label: "조사", hint: "담당들이 동시에 기록을 확인" },
  { id: "wrap", label: "정리 · 결론", hint: "담당 정리와 지휘관 판단" },
] as const;

function phaseOf(i: Item): (typeof PHASES)[number]["id"] {
  if (i.kind === "router") return "route";
  if (i.kind === "done" || i.kind === "verdict") return "wrap";
  return "look";
}

function toolText(tool: string, args: Record<string, unknown>) {
  const inner = Object.entries(args)
    .map(([k, v]) => `${k}=${JSON.stringify(v)}`)
    .join(", ");
  return `${tool}(${inner})`;
}

/** 이벤트를 시간 순서대로 조사 흐름 줄로 바꾼다. 도구 결과는 그 도구 호출 줄에 붙인다 */
function timeline(events: AgentEvent[]): Item[] {
  const items: Item[] = [];
  for (const e of events) {
    const key = String(e.seq);
    if (e.type === "router_decision") {
      items.push({ example: e.example, kind: "router", key, at: e.at, who: "router", text: `${e.severity}로 분류하고 담당 ${e.agents.length}명에게 보냈어요` });
    } else if (e.type === "tool_call") {
      items.push({ example: e.example, kind: "step", key: e.call_id, at: e.at, who: e.agent, thought: easyWords(e.thought), name: e.tool, tool: toolText(e.tool, e.args) });
    } else if (e.type === "tool_result") {
      const step = items.find((i) => i.kind === "step" && i.key === e.call_id);
      if (step?.kind === "step") step.result = { text: plainResult(step.name, e.summary, e.records), summary: e.summary, records: e.records, chart: e.chart };
    } else if (e.type === "extra_check_started") {
      items.push({ example: e.example, kind: "extra", key: `x-${e.check_id}`, at: e.at, who: "extra", title: e.title });
    } else if (e.type === "extra_check_done") {
      const x = items.find((i) => i.kind === "extra" && i.key === `x-${e.check_id}`);
      if (x?.kind === "extra") x.summary = e.summary;
    } else if (e.type === "agent_done") {
      items.push({ example: e.example, kind: "done", key, at: e.at, who: e.report.agent, conclusion: easyWords(e.report.conclusion), unknowns: e.report.unknowns.map(easyWords) });
    } else if (e.type === "retry_requested") {
      items.push({ example: e.example, kind: "retry", key, at: e.at, who: "commander", agent: e.agent, round: e.round, question: easyWords(e.question) });
    } else if (e.type === "analysis_done") {
      items.push({ example: e.example, kind: "verdict", key, at: e.at, who: "commander", text: `원인은 "${easyWords(e.diagnosis.cause)}"로 정리했어요`, uncertain: false });
    } else if (e.type === "cause_uncertain") {
      items.push({ example: e.example, kind: "verdict", key, at: e.at, who: "commander", text: "근거가 부족해 원인을 지어내지 않고 사람에게 넘겨요", uncertain: true });
    }
  }
  return items;
}

function Card({
  title,
  right,
  className = "",
  children,
}: {
  title: string;
  right?: React.ReactNode;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <section className={`rounded-xl bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.06)] ring-1 ring-slate-200/70 ${className}`}>
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-[11px] font-semibold uppercase tracking-[0.08em] text-slate-400">{title}</h2>
        {right}
      </div>
      {children}
    </section>
  );
}

function StatusText({ status }: { status: Status }) {
  if (status === "완료") return <span className="text-xs font-semibold text-emerald-600">완료</span>;
  if (status === "조사 중…")
    return (
      <span className="flex items-center gap-1 text-xs font-semibold text-amber-600">
        <Loader2 size={11} className="animate-spin" />
        조사 중
      </span>
    );
  return <span className="text-xs font-medium text-slate-400">대기</span>;
}

/** 에이전트가 실제로 읽은 원문: 결과 문장, 조회 명령, 기록 ID */
function Original({ tool, result }: { tool: string; result: Result }) {
  return (
    <div className="mt-1 space-y-2 break-all text-[11px] leading-5 text-slate-500">
      <p>{result.summary}</p>
      <p className="font-mono text-slate-400">{tool}</p>
      {result.records.length > 0 && (
        <p className="font-mono text-[10.5px] text-slate-400">기록 ID: {result.records.map((r) => r.id).join(", ")}</p>
      )}
    </div>
  );
}

function Row({ item }: { item: Item }) {
  const c = COLOR[item.who];
  const running = (item.kind === "step" && !item.result) || (item.kind === "extra" && !item.summary);
  return (
    <li
      className={`animate-fade-up grid grid-cols-[64px_16px_1fr] gap-3 rounded-lg px-3 py-3 transition-colors ${
        running ? "bg-amber-50/70" : "hover:bg-slate-50"
      }`}
    >
      <span className="pt-0.5 font-mono text-[11px] tabular-nums text-slate-400">{hms(item.at)}</span>
      <span className="flex justify-center pt-1.5">
        <span className={`h-2.5 w-2.5 rounded-full ${c.dot} ${running ? "animate-pulse" : ""}`} />
      </span>
      <div className="min-w-0 text-sm">
        {item.example && <ExampleBadge className="mb-1" />}
        {item.kind === "router" && (
          <p className="leading-6">
            <b className={c.text}>{c.name}</b> {item.text}
          </p>
        )}

        {item.kind === "step" && (
          <>
            <p className="leading-6">
              <b className={c.text}>{c.name}</b> {item.thought}
            </p>
            {running && <p className="mt-0.5 text-[11px] text-amber-700">⟳ 기록 확인 중</p>}
            {item.result && (
              <div className="animate-fade-up mt-2.5 max-w-[560px] rounded-lg border border-slate-200 bg-white px-3.5 py-3">
                <p className="text-[13px] font-semibold text-slate-900">{item.result.text}</p>
                {item.result.chart && (
                  <div className="mt-2">
                    <ResultViz viz={item.result.chart} />
                  </div>
                )}
                <details className="mt-2 text-[11px] text-slate-400">
                  <summary className="cursor-pointer hover:text-slate-600">원문 보기</summary>
                  <Original tool={item.tool} result={item.result} />
                </details>
              </div>
            )}
          </>
        )}

        {item.kind === "extra" && (
          <>
            <p className="leading-6">
              <b className={c.text}>{c.name}</b> {item.title} 여부를 확인할게요
            </p>
            {item.summary && (
              <p className="animate-fade-up mt-2 inline-flex rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-[13px]">
                {item.summary}
              </p>
            )}
          </>
        )}

        {item.kind === "done" && (
          <div className="border-l-2 border-slate-300 pl-3">
            <p className="text-[11px] font-semibold text-slate-400">{AGENT_LABEL[item.who]} 정리</p>
            <p className="mt-0.5 font-semibold text-slate-900">{item.conclusion}</p>
            {item.unknowns.length > 0 && (
              <p className="mt-1 text-xs text-amber-700">확인하지 못한 것: {item.unknowns.join(", ")}</p>
            )}
          </div>
        )}

        {item.kind === "verdict" && (
          <p className="leading-6">
            <b className={c.text}>지휘관</b> {item.text}
          </p>
        )}

        {item.kind === "retry" && (
          <p className="leading-6">
            <b className={c.text}>{c.name}</b>{" "}
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-500">
              재조사 {item.round}회
            </span>{" "}
            {AGENT_LABEL[item.agent]}에게: “{item.question}”
          </p>
        )}
      </div>
    </li>
  );
}

function Tag({ who }: { who: Who }) {
  const c = COLOR[who];
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-md px-1.5 py-0.5 text-[11px] font-semibold ${c.chip}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${c.dot}`} />
      {c.name}
    </span>
  );
}

/** 전체 보기의 한 줄: 짧게 보여 주고, 누르면 도구·차트·기록까지 펼친다 */
function CompactRow({ item }: { item: Item }) {
  const [open, setOpen] = useState(false);
  const running = (item.kind === "step" && !item.result) || (item.kind === "extra" && !item.summary);
  const expandable = item.kind === "step" && !!item.result;

  if (item.kind === "verdict") {
    return (
      <li className={`animate-fade-up mx-3 my-1 rounded-lg px-4 py-3 text-sm ${item.uncertain ? "bg-amber-50 text-amber-900" : "bg-slate-900 text-white"}`}>
        <span className="mr-2 text-[11px] font-semibold opacity-60">지휘관 결론</span>
        <b className="font-semibold">{item.text}</b>
        {item.example && <ExampleBadge className="ml-2" />}
      </li>
    );
  }

  let main: React.ReactNode = null;
  let sub: React.ReactNode = null;
  if (item.kind === "router") main = item.text;
  if (item.kind === "step") {
    main = item.thought;
    sub = item.result ? item.result.text : null;
  }
  if (item.kind === "extra") {
    main = `${item.title} 여부 확인`;
    sub = item.summary ?? null;
  }
  if (item.kind === "done") {
    main = <b className="font-semibold text-slate-900">{item.conclusion}</b>;
    sub = item.unknowns.length > 0 ? <span className="text-amber-700">확인하지 못한 것: {item.unknowns.join(", ")}</span> : null;
  }
  if (item.kind === "retry") main = `재조사 ${item.round}회 · ${AGENT_LABEL[item.agent]}에게 “${item.question}”`;

  return (
    <li className="animate-fade-up">
      <button
        type="button"
        disabled={!expandable}
        onClick={() => setOpen((v) => !v)}
        className={`grid w-full grid-cols-[60px_76px_1fr_16px] items-start gap-3 rounded-lg px-3 py-2.5 text-left text-sm transition-colors ${
          running ? "bg-amber-50/70" : expandable ? "hover:bg-slate-50" : ""
        } ${open ? "bg-slate-50" : ""}`}
      >
        <span className="pt-0.5 font-mono text-[11px] tabular-nums text-slate-400">{hms(item.at)}</span>
        <span className="pt-px">
          <Tag who={item.who} />
        </span>
        <span className="min-w-0">
          <span className="block leading-6 text-slate-700">
            {item.kind === "done" && <span className="mr-1.5 text-[11px] font-semibold text-slate-400">정리</span>}
            {main}
            {item.example && <ExampleBadge className="ml-2" />}
          </span>
          {running ? (
            <span className="mt-0.5 flex items-center gap-1.5 text-xs text-amber-700">
              <Loader2 size={11} className="animate-spin" />
              기록 확인 중
            </span>
          ) : (
            sub && (
              <span className="mt-0.5 flex items-start gap-1.5 text-[13px] font-medium text-slate-900">
                {item.kind !== "done" && <span className="text-slate-300">→</span>}
                <span>{sub}</span>
              </span>
            )
          )}
        </span>
        <span className="pt-1 text-slate-300">
          {expandable && <ChevronDown size={14} className={`transition-transform ${open ? "rotate-180" : ""}`} />}
        </span>
      </button>
      {open && item.kind === "step" && item.result && (
        <div className="animate-fade-up mb-2 ml-[163px] mr-3 rounded-lg border border-slate-200 px-3.5 py-3">
          {item.result.chart && (
            <div className="mb-3 max-w-[480px]">
              <ResultViz viz={item.result.chart} />
            </div>
          )}
          <p className="text-[11px] font-semibold text-slate-400">원문</p>
          <Original tool={item.tool} result={item.result} />
        </div>
      )}
    </li>
  );
}

/** 전체 보기: 단계별로 묶어서 보여 준다 */
function Overview({ items }: { items: Item[] }) {
  return (
    <div className="mt-3 space-y-5">
      {PHASES.map((ph, n) => {
        const list = items.filter((i) => phaseOf(i) === ph.id);
        if (list.length === 0) return null;
        return (
          <section key={ph.id}>
            <div className="mb-1 flex items-center gap-2 px-0">
              <span className="grid h-5 w-5 place-items-center rounded-full bg-slate-900 text-[10px] font-bold text-white">
                {n + 1}
              </span>
              <h3 className="text-[13px] font-semibold text-slate-900">{ph.label}</h3>
              <span className="text-xs text-slate-400">{ph.hint}</span>
              <span className="ml-auto text-xs tabular-nums text-slate-400">{list.length}건</span>
            </div>
            <ol className="-mx-3 space-y-px">
              {list.map((i) => (
                <CompactRow key={i.key} item={i} />
              ))}
            </ol>
          </section>
        );
      })}
    </div>
  );
}

function NextButton({ href, analysis }: { href: string; analysis: boolean }) {
  return (
    <Link
      href={href}
      className="group flex animate-fade-up items-center justify-center gap-2 rounded-lg bg-slate-900 px-5 py-3 text-sm font-semibold text-white shadow-sm transition hover:bg-slate-800"
    >
      {analysis ? "원인 분석 보기" : "원인 불확실 · 결과 보기"}
      <ArrowRight size={15} className="transition-transform group-hover:translate-x-0.5" />
    </Link>
  );
}

export default function InvestigatePage() {
  const { runId, events, all, last } = useRun();
  const [filter, setFilter] = useState<AgentName | "all">("all");
  if (!runId) return <NoRun />;

  const alert = last("alert_received");
  const router = last("router_decision");
  if (!router) return <Waiting text="Router가 알림을 읽고 있어요…" />;

  const analysis = last("analysis_done");
  const uncertain = last("cause_uncertain");
  const retries = all("retry_requested");

  const agents = router.agents.map((name) => {
    const started = events.findLast((e) => e.type === "agent_started" && e.agent === name);
    const done = events.findLast((e) => e.type === "agent_done" && e.report.agent === name);
    const status: Status = !started ? "대기" : done && done.seq > started.seq ? "완료" : "조사 중…";
    return { name, status, example: started?.example };
  });
  const extras = all("extra_check_started").map((s) => ({
    id: s.check_id,
    example: s.example,
    title: s.title,
    status: (all("extra_check_done").some((d) => d.check_id === s.check_id) ? "완료" : "조사 중…") as Status,
  }));
  const total = agents.length + extras.length;
  const doneCount = [...agents, ...extras].filter((r) => r.status === "완료").length;

  const items = timeline(events);
  const shown = filter === "all" ? items : items.filter((i) => i.who === filter);
  // 지휘관이 원인을 정했으면 그 결론을, 아니면 담당 보고 중 가장 확신 높은 후보를 보여 준다
  const top = topCause(events);
  const lead = analysis
    ? { cause: analysis.diagnosis.cause, confidence: analysis.diagnosis.confidence, by: "지휘관 결론", example: analysis.example }
    : top?.confidence
      ? { cause: top.cause, confidence: top.confidence, by: `${AGENT_LABEL[top.by]} 보고`, example: top.example }
      : undefined;
  const next = analysis ? "/analysis" : uncertain ? "/analysis/uncertain" : null;
  const excluded = ALL_AGENTS.filter((a) => !router.agents.includes(a));

  const elapsed = alert
    ? Math.max(0, Math.round((Date.parse(events[events.length - 1].at) - Date.parse(alert.at)) / 1000))
    : 0;
  const clock = `${String(Math.floor(elapsed / 60)).padStart(2, "0")}:${String(elapsed % 60).padStart(2, "0")}`;

  const commanderText = analysis
    ? `근거가 모였어요. 원인은 "${easyWords(analysis.diagnosis.cause)}"로 정리했어요.`
    : uncertain
      ? "재조사를 해도 근거가 부족해요. 원인을 지어내지 않고 사람에게 넘길게요."
      : retries.length > 0
        ? `${AGENT_LABEL[retries[retries.length - 1].agent]}에게 한 번 더 확인을 요청했어요.`
        : "근거가 모이는 중이에요. 담당 보고를 기다리고 있어요.";

  return (
    <div className="space-y-5">
      {/* 제목 */}
      <div className="flex animate-fade-up items-end justify-between gap-4">
        <div>
          <p className="flex items-center gap-2 text-sm font-semibold text-slate-500">
            {next ? (
              <span className="text-emerald-600">조사 완료</span>
            ) : (
              <>
                <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" />
                조사 진행 중
              </>
            )}
          </p>
          <RunTitle />
        </div>
        {next ? (
          <NextButton href={next} analysis={!!analysis} />
        ) : (
          <span className="flex items-center gap-2 rounded-lg bg-white px-5 py-3 text-sm font-medium text-slate-400 ring-1 ring-slate-200">
            <Loader2 size={14} className="animate-spin" />
            지휘관 판단 기다리는 중
          </span>
        )}
      </div>

      <ExampleNotice />

      {/* 요약 칸 4개 */}
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-[1.35fr_1fr_1.2fr_1fr]">
        <Card title="알림 (증상이 보인 곳)">
          {alert ? (
            <>
              <p className="mt-2 text-[15px] font-semibold">{alertText(alert.alert).service}</p>
              <p className="mt-0.5 text-sm text-slate-600">{alertText(alert.alert).what}</p>
              {alertText(alert.alert).value && (
                <p
                  className={`mt-2 text-4xl font-bold tracking-tight ${router.severity === "P1" ? "text-red-600" : "text-slate-900"}`}
                >
                  {alertText(alert.alert).value}
                </p>
              )}
              <p className="mt-2 text-xs text-slate-400">
                <TriggerTag source={alert.alert.source} /> {md(alert.alert.fired_at)} {hm(alert.alert.fired_at)} 발생 {alert.example && <ExampleBadge />}
              </p>
            </>
          ) : (
            <p className="mt-3 text-sm text-slate-400">알림 정보를 기다리는 중</p>
          )}
        </Card>

        <Card title="진행">
          <p className="mt-2 text-4xl font-bold tabular-nums tracking-tight">
            {doneCount}
            <span className="text-2xl text-slate-300">/{total}</span>
          </p>
          <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-slate-100">
            <div
              className={`h-full rounded-full transition-[width] duration-700 ${
                total > 0 && doneCount === total ? "bg-emerald-500" : "bg-slate-900"
              }`}
              style={{ width: `${total ? (doneCount / total) * 100 : 0}%` }}
            />
          </div>
          <p className="mt-2 text-xs text-slate-400">
            경과 <b className="font-semibold tabular-nums text-slate-600">{clock}</b> · 재조사{" "}
            <b className="font-semibold tabular-nums text-slate-600">{retries.length}</b>/2
          </p>
        </Card>

        <Card title={analysis ? "원인 (지휘관 결론)" : "유력 원인"}>
          {lead ? (
            <>
              <p className="mt-2 line-clamp-2 text-[15px] font-semibold leading-6">{easyWords(lead.cause)}</p>
              <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-slate-100">
                <div
                  className={`h-full rounded-full transition-[width] duration-700 ${
                    lead.confidence === "high" ? "bg-red-500" : "bg-amber-500"
                  }`}
                  style={{ width: `${CONFIDENCE_WIDTH[lead.confidence]}%` }}
                />
              </div>
              <p className="mt-2 text-xs text-slate-400">
                확신 {CONFIDENCE_LABEL[lead.confidence]} · {lead.by} {lead.example && <ExampleBadge />}
              </p>
            </>
          ) : (
            <p className="mt-3 text-sm text-slate-400">담당 보고를 기다리는 중</p>
          )}
        </Card>

        <Card title="담당">
          <ul className="mt-3 space-y-2 text-sm">
            {agents.map((a) => (
              <li key={a.name} className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-2">
                  <span className={`h-2 w-2 rounded-full ${COLOR[a.name].dot}`} />
                  {COLOR[a.name].name}
                  {a.example && <ExampleBadge />}
                </span>
                <StatusText status={a.status} />
              </li>
            ))}
            {extras.map((x) => (
              <li key={x.id} className="flex items-center justify-between gap-2 text-slate-500">
                <span className="flex min-w-0 items-center gap-2">
                  <span className="h-2 w-2 shrink-0 rounded-full bg-amber-500" />
                  <span className="truncate">{x.title}</span>
                  {x.example && <ExampleBadge />}
                </span>
                <StatusText status={x.status} />
              </li>
            ))}
          </ul>
        </Card>
      </div>

      {/* 조사 흐름 + 오른쪽 칸 */}
      <div className="grid items-start gap-5 lg:grid-cols-[1fr_340px]">
        <Card
          title="조사 흐름"
          right={
            <div className="flex flex-wrap gap-1.5 text-xs">
              {(["all", ...router.agents] as const).map((f) => {
                const active = filter === f;
                return (
                  <button
                    key={f}
                    onClick={() => setFilter(f)}
                    className={`rounded-full px-3 py-1 font-medium transition-colors ${
                      active
                        ? "bg-slate-900 text-white"
                        : f === "all"
                          ? "bg-slate-100 text-slate-600 hover:bg-slate-200"
                          : `${COLOR[f].chip} hover:brightness-95`
                    }`}
                  >
                    {f === "all" ? "전체" : COLOR[f].name}
                  </button>
                );
              })}
            </div>
          }
        >
          {shown.length === 0 ? (
            <p className="py-8 text-center text-sm text-slate-400">아직 조사한 내용이 없어요</p>
          ) : filter === "all" ? (
            <Overview items={items} />
          ) : (
            <ol className="-mx-3 -mb-2 mt-3 space-y-0.5">
              {shown.map((i) => (
                <Row key={i.key} item={i} />
              ))}
            </ol>
          )}
        </Card>

        <div className="space-y-5 lg:sticky lg:top-[118px]">
          <Card title="원인 후보" right={<span className="text-[11px] text-slate-400">보고마다 바뀜</span>}>
            <div className="mt-4">
              <CauseList events={events} />
            </div>
          </Card>

          <Card title="지휘관">
            <p className="mt-3 text-sm leading-6 text-slate-700">{commanderText}</p>
            {next ? (
              <div className="mt-4">
                <NextButton href={next} analysis={!!analysis} />
              </div>
            ) : (
              <p className="mt-2 text-xs leading-5 text-slate-400">
                지휘관이 보고를 모아 원인을 정하면 ③ 원인 분석으로 넘어갈 수 있어요.
              </p>
            )}
          </Card>

          <Card title="에이전트 대화">
            <div className="mt-4">
              <Chat events={events} />
            </div>
          </Card>
        </div>
      </div>

      {/* 조사 배경: Router 판단 · 비슷한 과거 장애 */}
      <div className="grid gap-5 lg:grid-cols-2">
        <Card
          title="Router 판단"
          right={
            <span className="flex items-center gap-1 text-xs font-semibold text-emerald-600">
              {router.example && <ExampleBadge />}
              <Check size={12} strokeWidth={3} />
              완료
            </span>
          }
        >
          <p className="mt-3 text-sm leading-6 text-slate-700">{easyWords(router.thought)}</p>
          <dl className="mt-4 grid grid-cols-[88px_1fr] gap-y-2.5 text-sm">
            <dt className="text-slate-400">심각도</dt>
            <dd>
              <b className={router.severity === "P1" ? "text-red-600" : ""}>{router.severity}</b>
              <span className="text-slate-500"> → {router.route === "investigate" ? "조사 시작" : "기록만 남김"}</span>
            </dd>
            <dt className="text-slate-400">보낸 담당</dt>
            <dd className="flex flex-wrap items-center gap-1.5">
              {router.agents.map((a) => (
                <span key={a} className={`rounded-full px-2 py-0.5 text-xs font-medium ${COLOR[a].chip}`}>
                  {AGENT_LABEL[a]}
                </span>
              ))}
              {excluded.length > 0 && (
                <span className="text-xs text-slate-400">제외: {excluded.map((a) => AGENT_LABEL[a]).join(", ")}</span>
              )}
            </dd>
            <dt className="text-slate-400">조사 범위</dt>
            <dd>
              {md(router.scope.start)} {hm(router.scope.start)} ~ {hm(router.scope.end)} · {router.scope.targets.map(serviceText).join(" · ")}
            </dd>
          </dl>
        </Card>

        <Card title="비슷한 과거 장애" right={<span className="text-[11px] text-slate-400">참고만, 원인은 새로 조사</span>}>
          {router.similar_incidents.length === 0 ? (
            <p className="mt-3 text-sm text-slate-400">비슷한 과거 장애가 없어요</p>
          ) : (
            <ul className="mt-3 space-y-3">
              {router.similar_incidents.map((p) => (
                <li key={p.id} className="rounded-lg border border-slate-200 p-4 text-sm">
                  <div className="flex items-start justify-between gap-2">
                    <b>
                      {p.title} {router.example && <ExampleBadge className="ml-1" />}
                    </b>
                    <span className="shrink-0 font-mono text-[11px] text-slate-400">{p.id}</span>
                  </div>
                  <dl className="mt-2 grid grid-cols-[64px_1fr] gap-y-1.5">
                    <dt className="text-slate-400">증상</dt>
                    <dd>{p.symptom}</dd>
                    <dt className="text-slate-400">원인</dt>
                    <dd>{p.cause}</dd>
                    <dt className="text-slate-400">고친 방법</dt>
                    <dd>{p.fix}</dd>
                  </dl>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
