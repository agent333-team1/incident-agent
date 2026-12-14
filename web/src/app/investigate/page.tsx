"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, Check, Loader2, RotateCcw } from "lucide-react";
import { StatusBadge } from "@/components/ui";
import { ResultViz } from "./viz";
import { useTypewriter } from "./typewriter";
import { WarRoom } from "./warroom";
import {
  AGENTS,
  EXTRAS,
  PAST_INCIDENTS,
  ROUTER,
  type Agent,
  type Extra,
  SECONDS_PER_TICK,
  type Step,
} from "./data";

type Status = "대기" | "조사 중…" | "완료";

const ACCENT = {
  App: "bg-blue-500",
  DB: "bg-violet-500",
  Infra: "bg-emerald-500",
} as const;

const INITIAL = { App: "A", DB: "D", Infra: "I" } as const;

function Thread({ step, t, accent }: { step: Step; t: number; accent: string }) {
  const [thinking, setThinking] = useState(true);
  useEffect(() => {
    const id = setTimeout(() => setThinking(false), 600);
    return () => clearTimeout(id);
  }, []);
  const n = useTypewriter(step.thought, !thinking);
  const typed = !thinking && n >= step.thought.length;
  const gotResult = typed && t >= step.resultAt;

  return (
    <div className="animate-fade-up relative pl-5">
      <span className={`absolute left-0 top-2 h-2 w-2 rounded-full ${accent}`} />
      {/* 생각 */}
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
      {/* 도구 실행 */}
      {typed && (
        <div className="animate-fade-up mt-2 flex items-start gap-2">
          <span className="mt-0.5 shrink-0 text-slate-400">
            {gotResult ? (
              <Check size={13} strokeWidth={3} className="text-emerald-600" />
            ) : (
              <Loader2 size={13} className="animate-spin" />
            )}
          </span>
          <code className="break-all font-mono text-[11.5px] leading-5 text-slate-500">
            {step.tool}
          </code>
        </div>
      )}
      {/* 결과 */}
      {gotResult && (
        <div className="animate-fade-up mt-3 rounded-lg border border-slate-200 p-3">
          <p className="mb-2 text-[13px] font-medium text-slate-900">{step.result}</p>
          <ResultViz viz={step.viz} />
        </div>
      )}
    </div>
  );
}

function AgentCard({ agent, t }: { agent: Agent; t: number }) {
  const status: Status = t >= agent.doneAt ? "완료" : t >= 2 ? "조사 중…" : "대기";
  const visible = agent.steps.filter((s) => t >= s.startAt);
  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex items-center justify-between">
        <h3 className="flex items-center gap-2.5 font-semibold">
          <span
            className={`grid h-7 w-7 place-items-center rounded-full text-xs font-bold text-white ${ACCENT[agent.key]}`}
          >
            {INITIAL[agent.key]}
          </span>
          {agent.name}
        </h3>
        <StatusBadge status={status} />
      </div>
      <div className="relative mt-5 space-y-5">
        <span className="absolute bottom-2 left-[3px] top-3 w-px bg-slate-200" />
        {visible.length === 0 && (
          <p className="pl-5 text-sm text-slate-400">Router의 지시를 기다리는 중</p>
        )}
        {visible.map((s) => (
          <Thread key={s.tool} step={s} t={t} accent={ACCENT[agent.key]} />
        ))}
      </div>
      <div className="mt-5 border-t border-slate-100 pt-3 text-sm">
        {status === "완료" ? (
          <p className="animate-fade-up">
            <span className="mr-1.5 text-[11px] font-semibold text-slate-400">요약</span>
            <b className="font-semibold">{agent.summary}</b>
          </p>
        ) : (
          <span className="text-slate-400">요약은 조사가 끝나면 표시</span>
        )}
      </div>
    </section>
  );
}

function Toggle({ on }: { on: boolean }) {
  return (
    <span
      className={`relative inline-block h-6 w-10 shrink-0 rounded-full transition ${
        on ? "bg-slate-900" : "bg-slate-300"
      }`}
    >
      <span
        className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
          on ? "left-[18px]" : "left-0.5"
        }`}
      />
    </span>
  );
}

export default function InvestigatePage() {
  const [t, setT] = useState(0);
  const [run, setRun] = useState(0);
  const [open, setOpen] = useState(true);
  const [enabled, setEnabled] = useState<Record<string, boolean>>(
    Object.fromEntries(EXTRAS.map((e) => [e.id, !!e.preset])),
  );
  const [userStart, setUserStart] = useState<Record<string, number>>({});

  const times = (e: Extra) =>
    userStart[e.id] !== undefined
      ? { startAt: userStart[e.id], resultAt: userStart[e.id] + 3 }
      : e.preset;
  const extraStatus = (e: Extra): Status => {
    const tm = times(e);
    if (!tm || t < tm.startAt) return "대기";
    return t >= tm.resultAt ? "완료" : "조사 중…";
  };

  const activeExtras = EXTRAS.filter((e) => enabled[e.id]);
  const routerDone = t >= ROUTER.doneAt;
  const rows: { name: string; status: Status }[] = [
    ...AGENTS.map((a) => ({
      name: a.name,
      status: (t >= a.doneAt ? "완료" : t >= 2 ? "조사 중…" : "대기") as Status,
    })),
    ...activeExtras.map((e) => ({ name: e.title, status: extraStatus(e) })),
  ];
  const done = rows.filter((r) => r.status === "완료").length;
  const allDone = routerDone && done === rows.length;

  useEffect(() => {
    if (allDone) return;
    const id = setInterval(() => setT((x) => x + 1), 900);
    return () => clearInterval(id);
  }, [allDone, run]);

  const replay = () => {
    setT(0);
    setRun((r) => r + 1);
    setUserStart({});
    setEnabled(Object.fromEntries(EXTRAS.map((e) => [e.id, !!e.preset])));
  };

  return (
    <div>
      <div className="mb-7 flex items-start justify-between gap-4 animate-fade-up">
        <div>
          <p className="flex items-center gap-2 text-sm font-semibold text-slate-500">
            {allDone ? (
              <span className="text-emerald-600">조사 완료</span>
            ) : (
              <>
                <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" />
                조사 진행 중
              </>
            )}
          </p>
          <h1 className="mt-3 flex items-center gap-3 text-[28px] font-semibold tracking-tight">
            <span className="rounded border border-red-600 px-1.5 py-0.5 text-[13px] font-bold leading-none text-red-600">
              P1
            </span>
            주문 API 5xx 급증
          </h1>
          <p className="mt-3 text-[15px] text-slate-600">
            02:13 알림 · 세 담당이 동시에 조사한다
          </p>
        </div>
        <div className="flex items-center gap-4">
          <span className="text-[13px] text-slate-500">
            조사 경과{" "}
            <b className="font-semibold tabular-nums text-slate-900">
              {String(Math.floor((t * SECONDS_PER_TICK) / 60)).padStart(2, "0")}:
              {String((t * SECONDS_PER_TICK) % 60).padStart(2, "0")}
            </b>
          </span>
        <button
          onClick={replay}
          className="flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-600 hover:border-slate-900 hover:text-slate-900"
        >
          <RotateCcw size={14} /> 다시 재생
        </button>
        </div>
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
                    분류 LLM · 도구 없음
                  </span>
                </h2>
                <StatusBadge status={routerDone ? "완료" : "조사 중…"} />
              </div>
              <div className="mt-4 rounded-lg border border-dashed border-slate-300 bg-slate-50/60 p-4 text-sm leading-6">
                <p>
                  <b>입력</b> {ROUTER.input}
                </p>
                <p className="text-slate-500">{ROUTER.similar}</p>
                {routerDone ? (
                  <p className="mt-2 animate-fade-up">
                    <b>생각</b> {ROUTER.thought}
                  </p>
                ) : (
                  <div className="mt-3 space-y-2">
                    <div className="h-3 w-full animate-pulse rounded bg-slate-200" />
                    <div className="h-3 w-2/3 animate-pulse rounded bg-slate-200" />
                  </div>
                )}
              </div>
              {routerDone && (
                <div className="mt-5 grid animate-fade-up gap-6 md:grid-cols-[120px_1fr_1fr]">
                  <div>
                    <h3 className="text-xs font-bold text-slate-500">심각도 판정</h3>
                    <p className="mt-2 text-4xl font-bold text-red-600">
                      {ROUTER.severity}
                    </p>
                    <p className="text-sm text-slate-500">→ {ROUTER.route}</p>
                  </div>
                  <div className="text-sm">
                    <h3 className="text-xs font-bold text-slate-500">선택한 담당</h3>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {ROUTER.agents.map((a) => (
                        <span
                          key={a}
                          className="rounded border border-slate-900 px-2 py-0.5 text-xs font-semibold text-slate-900"
                        >
                          ✓ {a}
                        </span>
                      ))}
                    </div>
                    <p className="mt-3 text-xs text-slate-500">제외한 담당: 없음</p>
                  </div>
                  <div className="text-sm leading-7">
                    <h3 className="text-xs font-bold text-slate-500">
                      조사 범위 (각 담당에 전달)
                    </h3>
                    <p className="mt-2">
                      시간: <b>{ROUTER.scope.time}</b>
                    </p>
                    <p>대상: {ROUTER.scope.targets}</p>
                  </div>
                </div>
              )}
              <p className="mt-5 border-t border-slate-100 pt-3 text-xs text-slate-500">
                {ROUTER.rule}
              </p>
            </div>
          </section>

          <WarRoom t={t} />

          {/* 비슷한 과거 장애 */}
          <section className="rounded-lg border border-slate-200 bg-white p-6">
            <h2 className="flex items-center gap-2 text-[13px] font-semibold text-slate-500">
              비슷한 과거 장애
            </h2>
            <p className="mt-2 text-sm leading-6 text-slate-600">
              알림이 오면 과거 장애 기록(벡터 DB)에서 증상이 비슷한 기록을 자동으로 찾아 세 담당에게 전달한다.
              과거 원인은 참고만 하고, 이번 원인은 새로 조사한 근거로 정한다.
            </p>
            <div className="mt-4 grid gap-4 md:grid-cols-2">
              {PAST_INCIDENTS.map((p) => (
                <div
                  key={p.title}
                  className="rounded-lg border border-slate-200 p-5 text-sm transition hover:border-slate-400 hover:"
                >
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="font-bold">{p.title}</h3>
                    <span className="shrink-0 rounded border border-slate-200 px-1.5 py-0.5 text-xs text-slate-500">
                      비슷한 정도 [예시 %]
                    </span>
                  </div>
                  <dl className="mt-3 grid grid-cols-[64px_1fr] gap-y-2">
                    <dt className="text-slate-500">발생</dt>
                    <dd>{p.when}</dd>
                    <dt className="text-slate-500">증상</dt>
                    <dd>{p.symptom}</dd>
                    <dt className="text-slate-500">원인</dt>
                    <dd>{p.cause}</dd>
                    <dt className="text-slate-500">고친 방법</dt>
                    <dd>{p.fix}</dd>
                  </dl>
                  <p className="mt-4 border-t border-slate-100 pt-3">
                    <b>이번 조사에 반영</b> {p.applied}
                  </p>
                </div>
              ))}
            </div>
          </section>

          {/* 세 담당 */}
          <div className="grid gap-4 md:grid-cols-3">
            {AGENTS.map((a) => (
              <AgentCard key={a.key} agent={a} t={t} />
            ))}
          </div>

          {/* 추가 확인 */}
          <section className="rounded-lg border border-slate-200 bg-white p-6">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-[13px] font-semibold text-slate-500">
                  추가 확인
                </h2>
                <p className="mt-2 text-sm leading-6 text-slate-600">
                  세 담당 범위 밖의 원인을 골라 더 확인한다. 켜면 바로 조사를 시작하고, 끝난 항목은 근거로 남아 끌 수 없다.
                </p>
              </div>
              <button
                onClick={() => setOpen((v) => !v)}
                className="shrink-0 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-bold hover:border-slate-900"
              >
                {open ? "추가 확인 접기" : "추가 확인 펼치기"}
              </button>
            </div>

            {open && (
              <>
                <div className="mt-5 grid gap-3 md:grid-cols-2">
                  {EXTRAS.map((e) => {
                    const on = enabled[e.id];
                    const st = on ? extraStatus(e) : "대기";
                    const locked = on && st === "완료";
                    return (
                      <button
                        key={e.id}
                        disabled={locked}
                        onClick={() => {
                          setEnabled((p) => ({ ...p, [e.id]: !p[e.id] }));
                          if (!on) setUserStart((p) => ({ ...p, [e.id]: t }));
                        }}
                        className={`flex items-center gap-3 rounded-lg px-4 py-3 text-left transition disabled:cursor-not-allowed ${
                          on
                            ? "border border-slate-900 bg-slate-50"
                            : "border border-slate-200 bg-white hover:border-slate-400"
                        }`}
                      >
                        <Toggle on={on} />
                        <span className="flex-1">
                          <span className="block text-sm font-bold">{e.title}</span>
                          <span className="block text-xs text-slate-500">{e.desc}</span>
                        </span>
                        {on && <StatusBadge status={st} />}
                      </button>
                    );
                  })}
                </div>

                {activeExtras.length > 0 && (
                  <div className="mt-5 grid gap-4 md:grid-cols-2">
                    {activeExtras.map((e) => {
                      const st = extraStatus(e);
                      return (
                        <div
                          key={e.id}
                          className="animate-fade-up rounded-lg border border-slate-200 bg-slate-50/60 p-4 text-sm"
                        >
                          <div className="flex items-center justify-between">
                            <h3 className="font-bold">{e.title}</h3>
                            <StatusBadge status={st} />
                          </div>
                          <code className="mt-3 block break-all rounded-md bg-slate-100 px-3 py-2 font-mono text-[12px] leading-5 text-slate-700">
                            {e.tool}
                          </code>
                          {st === "완료" ? (
                            <p className="mt-2 animate-fade-up text-slate-900">
                              <b className="mr-1 text-slate-500">결과</b>
                              {e.result}
                            </p>
                          ) : (
                            <p className="mt-2 text-slate-500">결과 기다리는 중…</p>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </>
            )}
          </section>
        </div>

        {/* 조사 진행 사이드 */}
        <aside className="rounded-lg border border-slate-200 bg-white p-6 lg:sticky lg:top-40">
          <h2 className="text-[13px] font-semibold text-slate-500">
            조사 진행
          </h2>
          <p className="mt-4 text-3xl font-semibold tracking-tight">
            {done} <span className="text-slate-400">/ {rows.length}</span>{" "}
            <span className="text-lg font-bold text-slate-600">완료</span>
          </p>
          <div className="mt-3 h-2.5 overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full rounded-full bg-slate-900 transition-all duration-700"
              style={{ width: `${rows.length ? (done / rows.length) * 100 : 0}%` }}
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
            <span>0회 / 최대 2회</span>
          </div>
          <p className="mt-3 text-sm leading-6 text-slate-500">
            모두 끝나면 자동으로 결과를 모아 ③ 원인 분석으로 넘어간다.
          </p>
          {allDone ? (
            <Link
              href="/analysis"
              className="mt-4 flex w-full animate-fade-up items-center justify-center gap-2 rounded-lg bg-slate-900 py-3 text-sm font-bold text-white hover:bg-slate-700"
            >
              원인 분석 보기 <ArrowRight size={16} />
            </Link>
          ) : (
            <button
              disabled
              className="mt-4 w-full rounded-lg border border-slate-200 bg-slate-50 py-3 text-sm font-bold text-slate-400"
            >
              조사가 끝나면 이동할 수 있어요
            </button>
          )}
        </aside>
      </div>
    </div>
  );
}
