"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, Check, Loader2 } from "lucide-react";
import { StatusBadge } from "@/components/ui";
import { NoRun, RunTitle, Waiting } from "@/components/RunState";
import { AGENT_LABEL, type AgentName, type AgentRecord, type Chart, type EventOf, hm } from "@/lib/agent";
import { useRun } from "@/lib/run";
import { ResultViz } from "./viz";
import { useTypewriter } from "./typewriter";
import { WarRoom } from "./warroom";

type Status = "대기" | "조사 중…" | "완료";

const ALL_AGENTS: AgentName[] = ["service", "dependency", "infra"];

const ACCENT: Record<AgentName, string> = {
  service: "bg-blue-500",
  dependency: "bg-violet-500",
  infra: "bg-emerald-500",
};

const INITIAL: Record<AgentName, string> = { service: "S", dependency: "D", infra: "I" };

/** 도구 호출 한 번: 생각 → 도구 실행 → 결과 */
type Step = {
  callId: string;
  thought: string;
  tool: string;
  result?: { summary: string; records: AgentRecord[]; chart: Chart | null };
};

function toolText(tool: string, args: Record<string, unknown>) {
  const inner = Object.entries(args)
    .map(([k, v]) => `${k}=${JSON.stringify(v)}`)
    .join(", ");
  return `${tool}(${inner})`;
}

function Thread({ step, accent }: { step: Step; accent: string }) {
  const [thinking, setThinking] = useState(true);
  useEffect(() => {
    const id = setTimeout(() => setThinking(false), 600);
    return () => clearTimeout(id);
  }, []);
  const n = useTypewriter(step.thought, !thinking);
  const typed = !thinking && n >= step.thought.length;
  const result = typed ? step.result : undefined;

  return (
    <div className="animate-fade-up relative pl-5">
      <span className={`absolute left-0 top-2 h-2 w-2 rounded-full ${accent}`} />
      <div className="rounded-lg bg-slate-50 px-3 py-2.5 text-[13px] leading-6 text-slate-700">
        <span className="mr-1.5 text-[11px] font-semibold text-slate-400">생각</span>
        {thinking ? (
          <span className="inline-flex items-end gap-0.5 pb-1 align-middle">
            {[0, 150, 300].map((d) => (
              <span
                key={d}
                className="h-1 w-1 animate-bounce rounded-full bg-slate-400"
                style={{ animationDelay: `${d}ms` }}
              />
            ))}
          </span>
        ) : (
          <>
            {step.thought.slice(0, n)}
            {!typed && <span className="ml-px animate-pulse text-slate-400">▍</span>}
          </>
        )}
      </div>
      {typed && (
        <div className="animate-fade-up mt-2 flex items-start gap-2">
          <span className="mt-0.5 shrink-0 text-slate-400">
            {result ? (
              <Check size={13} strokeWidth={3} className="text-emerald-600" />
            ) : (
              <Loader2 size={13} className="animate-spin" />
            )}
          </span>
          <code className="break-all font-mono text-[11.5px] leading-5 text-slate-500">{step.tool}</code>
        </div>
      )}
      {result && (
        <div className="animate-fade-up mt-3 rounded-lg border border-slate-200 p-3">
          <p className="mb-2 text-[13px] font-medium text-slate-900">{result.summary}</p>
          {result.chart && <ResultViz viz={result.chart} />}
          {result.records.length > 0 ? (
            <p className="mt-2 break-all font-mono text-[10.5px] text-slate-400">
              기록 ID: {result.records.map((r) => r.id).join(", ")}
            </p>
          ) : (
            <p className="mt-2 text-[11px] text-amber-700">기록 없음 · 정상이 아니라 확인하지 못한 것</p>
          )}
        </div>
      )}
    </div>
  );
}

type AgentView = {
  name: AgentName;
  status: Status;
  steps: Step[];
  conclusion?: string;
  unknowns: string[];
  retries: EventOf<"retry_requested">[];
};

function AgentCard({ agent }: { agent: AgentView }) {
  const accent = ACCENT[agent.name];
  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex items-center justify-between">
        <h3 className="flex items-center gap-2.5 font-semibold">
          <span
            className={`grid h-7 w-7 place-items-center rounded-full text-xs font-bold text-white ${accent}`}
          >
            {INITIAL[agent.name]}
          </span>
          {AGENT_LABEL[agent.name]}
        </h3>
        <StatusBadge status={agent.status} />
      </div>
      <div className="relative mt-5 space-y-5">
        <span className="absolute bottom-2 left-[3px] top-3 w-px bg-slate-200" />
        {agent.steps.length === 0 && (
          <p className="pl-5 text-sm text-slate-400">
            {agent.status === "대기" ? "Router의 지시를 기다리는 중" : "조사할 거리를 정하는 중"}
          </p>
        )}
        {agent.steps.map((s) => (
          <Thread key={s.callId} step={s} accent={accent} />
        ))}
        {agent.retries.map((r) => (
          <div key={r.seq} className="animate-fade-up relative pl-5 text-[13px]">
            <span className="absolute left-0 top-2 h-2 w-2 rounded-full bg-slate-400" />
            <span className="text-[11px] font-semibold text-slate-400">재조사 {r.round}회 · 지휘관 질문</span>
            <p className="mt-1 leading-6">“{r.question}”</p>
          </div>
        ))}
      </div>
      <div className="mt-5 border-t border-slate-100 pt-3 text-sm">
        {agent.conclusion ? (
          <div className="animate-fade-up">
            <p>
              <span className="mr-1.5 text-[11px] font-semibold text-slate-400">요약</span>
              <b className="font-semibold">{agent.conclusion}</b>
            </p>
            {agent.unknowns.length > 0 && (
              <p className="mt-2 text-xs leading-5 text-slate-500">확인하지 못한 것: {agent.unknowns.join(", ")}</p>
            )}
          </div>
        ) : (
          <span className="text-slate-400">요약은 조사가 끝나면 표시</span>
        )}
      </div>
    </section>
  );
}

export default function InvestigatePage() {
  const { runId, events, all, last } = useRun();
  if (!runId) return <NoRun />;

  const alert = last("alert_received");
  const router = last("router_decision");
  if (!router) return <Waiting text="Router가 알림을 읽고 있어요…" />;

  const analysis = last("analysis_done");
  const uncertain = last("cause_uncertain");
  const retries = all("retry_requested");

  // 담당별로 이벤트를 모은다
  const agents: AgentView[] = router.agents.map((name) => {
    const steps: Step[] = [];
    for (const e of events) {
      if (e.type === "tool_call" && e.agent === name) {
        steps.push({ callId: e.call_id, thought: e.thought, tool: toolText(e.tool, e.args) });
      } else if (e.type === "tool_result" && e.agent === name) {
        const step = steps.find((s) => s.callId === e.call_id);
        if (step) step.result = { summary: e.summary, records: e.records, chart: e.chart };
      }
    }
    const started = events.findLast((e) => e.type === "agent_started" && e.agent === name);
    const done = events.findLast((e) => e.type === "agent_done" && e.report.agent === name);
    const report = done?.type === "agent_done" ? done.report : undefined;
    const status: Status = !started ? "대기" : done && done.seq > started.seq ? "완료" : "조사 중…";
    return {
      name,
      status,
      steps,
      conclusion: report?.conclusion,
      unknowns: report?.unknowns ?? [],
      retries: retries.filter((r) => r.agent === name),
    };
  });

  const extras = all("extra_check_started").map((s) => {
    const done = all("extra_check_done").find((d) => d.check_id === s.check_id);
    return { id: s.check_id, title: s.title, done };
  });

  const rows: { name: string; status: Status }[] = [
    ...agents.map((a) => ({ name: AGENT_LABEL[a.name], status: a.status })),
    ...extras.map((e) => ({ name: e.title, status: (e.done ? "완료" : "조사 중…") as Status })),
  ];
  const doneCount = rows.filter((r) => r.status === "완료").length;
  const next = analysis ? "/analysis" : uncertain ? "/analysis/uncertain" : null;
  const excluded = ALL_AGENTS.filter((a) => !router.agents.includes(a));

  // 조사 경과: 알림 시각부터 가장 최근 이벤트까지
  const elapsed = alert
    ? Math.max(0, Math.round((Date.parse(events[events.length - 1].at) - Date.parse(alert.at)) / 1000))
    : 0;

  return (
    <div>
      <div className="mb-7 flex items-start justify-between gap-4 animate-fade-up">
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
          <p className="mt-3 text-[15px] text-slate-600">
            {alert && `${hm(alert.alert.fired_at)} 알림 · `}
            {router.agents.length}명의 담당이 동시에 조사한다
          </p>
        </div>
        <span className="text-[13px] text-slate-500">
          조사 경과{" "}
          <b className="font-semibold tabular-nums text-slate-900">
            {String(Math.floor(elapsed / 60)).padStart(2, "0")}:{String(elapsed % 60).padStart(2, "0")}
          </b>
        </span>
      </div>

      <div className="grid items-start gap-6 lg:grid-cols-[1fr_300px]">
        <div className="space-y-6">
          {/* Router */}
          <section className="overflow-hidden rounded-lg border border-slate-200 bg-white">
            <div className="p-6">
              <div className="flex items-center justify-between">
                <h2 className="flex items-center gap-2 font-bold">
                  Router
                  <span className="rounded border border-slate-200 px-1.5 py-0.5 text-xs font-normal text-slate-500">
                    분류 · 도구 없음
                  </span>
                </h2>
                <StatusBadge status="완료" />
              </div>
              <div className="mt-4 rounded-lg border border-dashed border-slate-300 bg-slate-50/60 p-4 text-sm leading-6">
                {alert && (
                  <p>
                    <b>입력</b> {alert.alert.service} · {alert.alert.rule} · 지금 {alert.alert.value} (
                    {alert.alert.source} · {hm(alert.alert.fired_at)})
                  </p>
                )}
                {router.similar_incidents.length > 0 && (
                  <p className="text-slate-500">비슷한 과거 장애 {router.similar_incidents.length}건 참고</p>
                )}
                <p className="mt-2 animate-fade-up">
                  <b>생각</b> {router.thought}
                </p>
              </div>
              <div className="mt-5 grid animate-fade-up gap-6 md:grid-cols-[120px_1fr_1fr]">
                <div>
                  <h3 className="text-xs font-bold text-slate-500">심각도 판정</h3>
                  <p className={`mt-2 text-4xl font-bold ${router.severity === "P1" ? "text-red-600" : ""}`}>
                    {router.severity}
                  </p>
                  <p className="text-sm text-slate-500">
                    → {router.route === "investigate" ? "조사 시작" : "기록만 남김"}
                  </p>
                </div>
                <div className="text-sm">
                  <h3 className="text-xs font-bold text-slate-500">선택한 담당</h3>
                  <div className="mt-3 flex flex-wrap gap-2">
                    {router.agents.map((a) => (
                      <span
                        key={a}
                        className="rounded border border-slate-900 px-2 py-0.5 text-xs font-semibold text-slate-900"
                      >
                        ✓ {AGENT_LABEL[a]}
                      </span>
                    ))}
                  </div>
                  <p className="mt-3 text-xs text-slate-500">
                    제외한 담당: {excluded.length ? excluded.map((a) => AGENT_LABEL[a]).join(", ") : "없음"}
                  </p>
                </div>
                <div className="text-sm leading-7">
                  <h3 className="text-xs font-bold text-slate-500">조사 범위 (각 담당에 전달)</h3>
                  <p className="mt-2">
                    시간:{" "}
                    <b>
                      {hm(router.scope.start)} ~ {hm(router.scope.end)}
                    </b>
                  </p>
                  <p>대상: {router.scope.targets.join(" · ")}</p>
                </div>
              </div>
            </div>
          </section>

          <WarRoom events={events} />

          {/* 비슷한 과거 장애 */}
          {router.similar_incidents.length > 0 && (
            <section className="rounded-lg border border-slate-200 bg-white p-6">
              <h2 className="text-[13px] font-semibold text-slate-500">비슷한 과거 장애</h2>
              <p className="mt-2 text-sm leading-6 text-slate-600">
                과거 장애 기록에서 증상이 비슷한 기록을 찾아 담당에게 전달한다. 과거 원인은 참고만 하고, 이번 원인은
                새로 조사한 근거로 정한다.
              </p>
              <div className="mt-4 grid gap-4 md:grid-cols-2">
                {router.similar_incidents.map((p) => (
                  <div key={p.id} className="rounded-lg border border-slate-200 p-5 text-sm">
                    <div className="flex items-start justify-between gap-2">
                      <h3 className="font-bold">{p.title}</h3>
                      <span className="shrink-0 font-mono text-xs text-slate-400">{p.id}</span>
                    </div>
                    <dl className="mt-3 grid grid-cols-[64px_1fr] gap-y-2">
                      <dt className="text-slate-500">증상</dt>
                      <dd>{p.symptom}</dd>
                      <dt className="text-slate-500">원인</dt>
                      <dd>{p.cause}</dd>
                      <dt className="text-slate-500">고친 방법</dt>
                      <dd>{p.fix}</dd>
                    </dl>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* 담당 */}
          <div className={`grid gap-4 ${agents.length >= 3 ? "md:grid-cols-3" : "md:grid-cols-2"}`}>
            {agents.map((a) => (
              <AgentCard key={a.name} agent={a} />
            ))}
          </div>

          {/* 추가 확인 */}
          <section className="rounded-lg border border-slate-200 bg-white p-6">
            <h2 className="text-[13px] font-semibold text-slate-500">추가 확인</h2>
            <p className="mt-2 text-sm leading-6 text-slate-600">
              세 담당 범위 밖의 흔한 원인(트래픽 급증 등)을 따로 확인한다.
            </p>
            {extras.length === 0 ? (
              <p className="mt-4 text-sm text-slate-400">아직 시작한 추가 확인이 없어요</p>
            ) : (
              <div className="mt-5 grid gap-4 md:grid-cols-2">
                {extras.map((e) => (
                  <div key={e.id} className="animate-fade-up rounded-lg border border-slate-200 bg-slate-50/60 p-4 text-sm">
                    <div className="flex items-center justify-between">
                      <h3 className="font-bold">{e.title}</h3>
                      <StatusBadge status={e.done ? "완료" : "조사 중…"} />
                    </div>
                    {e.done ? (
                      <>
                        <p className="mt-2 animate-fade-up text-slate-900">
                          <b className="mr-1 text-slate-500">결과</b>
                          {e.done.summary}
                        </p>
                        {e.done.records.length > 0 && (
                          <p className="mt-2 break-all font-mono text-[10.5px] text-slate-400">
                            기록 ID: {e.done.records.map((r) => r.id).join(", ")}
                          </p>
                        )}
                      </>
                    ) : (
                      <p className="mt-2 text-slate-500">결과 기다리는 중…</p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>

        {/* 조사 진행 사이드 */}
        <aside className="rounded-lg border border-slate-200 bg-white p-6 lg:sticky lg:top-40">
          <h2 className="text-[13px] font-semibold text-slate-500">조사 진행</h2>
          <p className="mt-4 text-3xl font-semibold tracking-tight">
            {doneCount} <span className="text-slate-400">/ {rows.length}</span>{" "}
            <span className="text-lg font-bold text-slate-600">완료</span>
          </p>
          <div className="mt-3 h-2.5 overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full rounded-full bg-slate-900 transition-all duration-700"
              style={{ width: `${rows.length ? (doneCount / rows.length) * 100 : 0}%` }}
            />
          </div>
          <ul className="mt-4 text-sm">
            {rows.map((r) => (
              <li
                key={r.name}
                className="flex items-center justify-between border-b border-slate-100 py-2.5 last:border-0"
              >
                <span>{r.name}</span>
                <StatusBadge status={r.status} />
              </li>
            ))}
          </ul>
          <div className="mt-4 flex justify-between border-t border-slate-100 pt-4 text-sm text-slate-500">
            <span>재조사</span>
            <span>{retries.length}회 / 최대 2회</span>
          </div>
          <p className="mt-3 text-sm leading-6 text-slate-500">
            지휘관이 보고를 모아 원인을 정하면 ③ 원인 분석으로 넘어갈 수 있다.
          </p>
          {next ? (
            <Link
              href={next}
              className="mt-4 flex w-full animate-fade-up items-center justify-center gap-2 rounded-lg bg-slate-900 py-3 text-sm font-bold text-white hover:bg-slate-700"
            >
              {analysis ? "원인 분석 보기" : "원인 불확실 · 결과 보기"} <ArrowRight size={16} />
            </Link>
          ) : (
            <button
              disabled
              className="mt-4 w-full rounded-lg border border-slate-200 bg-slate-50 py-3 text-sm font-bold text-slate-400"
            >
              지휘관이 판단하면 이동할 수 있어요
            </button>
          )}
        </aside>
      </div>
    </div>
  );
}
