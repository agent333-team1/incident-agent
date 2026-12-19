"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Check, Loader2 } from "lucide-react";
import { useRun } from "@/lib/run";

type Scenario = {
  id: "found" | "uncertain";
  title: string;
  detail: string;
};

// 지금 에이전트 서버는 진짜 AI 대신 가짜 조사를 보낸다. 결말 두 가지 중에 고른다.
const SCENARIOS: Scenario[] = [
  { id: "found", title: "가짜 조사 · 원인을 찾는 경우", detail: "세 담당 조사 → 원인 확정 → 복구 승인 → 복구 확인 → 보고서" },
  { id: "uncertain", title: "가짜 조사 · 원인 불확실", detail: "기록이 비어 있어 재조사 2번 후 사람에게 넘김" },
];

// 알림을 비워 보내면 서버가 쓰는 예시 알림 (agent/fake.py 의 ALERT)
const ALERT = {
  source: "prometheus",
  service: "checkout",
  rule: "주문 실패율 > 5%",
  value: "18.6%",
};

const RECENT = [
  { time: "02:13", name: "주문 API 5xx 급증", sev: "P1", route: "세 담당 모두 조사", status: "조사 중 →" },
  { time: "01:40", name: "[예시] 배치 작업 지연", sev: "P3", route: "기록 · 메모만", status: "메모 남김" },
  { time: "어제 23:05", name: "[예시] 디스크 사용량 경고", sev: "P4", route: "기록 · 메모만", status: "메모 남김" },
];

// 5xx 비율(%) 데모 데이터 — 평소에는 1% 안팎, 장애가 나면 급등
const BASE = [1.1, 0.9, 1.3, 1.0, 1.2, 0.8, 1.1, 1.4, 1.0, 1.2, 0.9, 1.1, 1.3, 1.0, 1.2, 1.1, 0.9, 1.2, 1.0, 1.1, 1.3, 1.2];
const SPIKE = [2.4, 5.8, 10.6, 15.2, 17.9, 18.6, 18.2, 18.9];
const THRESHOLD = 5;
const Y_MAX = 20;
const W = 420;
const H = 120;

function ErrorChart({ spike }: { spike: number }) {
  const series = [...BASE, ...SPIKE.slice(0, spike)];
  const n = BASE.length + SPIKE.length - 1;
  const pt = (v: number, i: number) =>
    [(i / n) * W, H - (v / Y_MAX) * H] as const;
  const d = series
    .map((v, i) => {
      const [x, y] = pt(v, i);
      return `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const last = series[series.length - 1];
  const [lx, ly] = pt(last, series.length - 1);
  const over = last > THRESHOLD;
  const ty = H - (THRESHOLD / Y_MAX) * H;

  return (
    <div>
      <div className="flex items-baseline justify-between text-xs">
        <span className="text-slate-500">주문 실패율 · 최근 30분</span>
        <span
          className={`text-lg font-semibold tabular-nums ${
            over ? "text-red-600" : "text-slate-900"
          }`}
        >
          {last.toFixed(1)}%
        </span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="mt-2 w-full overflow-visible" aria-hidden>
        <line x1="0" x2={W} y1={ty} y2={ty} stroke="#94a3b8" strokeDasharray="4 4" />
        <text x={W} y={ty - 5} textAnchor="end" className="fill-slate-400 text-[10px]">
          임계 {THRESHOLD}%
        </text>
        <path
          d={d}
          fill="none"
          stroke={over ? "#dc2626" : "#334155"}
          strokeWidth="2"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        <circle cx={lx} cy={ly} r="4" fill={over ? "#dc2626" : "#334155"} />
        {over && (
          <circle cx={lx} cy={ly} r="4" fill="none" stroke="#dc2626" className="animate-ping" style={{ transformOrigin: `${lx}px ${ly}px` }} />
        )}
      </svg>
    </div>
  );
}

const STAGES = [
  { label: "조사 시작 요청", detail: "POST /investigate" },
  { label: "진행 상황 받기 연결", detail: "GET /status/{run_id}" },
  { label: "조사 화면으로 이동", detail: "세 담당이 곧 시작합니다" },
];

export default function Home() {
  const router = useRouter();
  const { start } = useRun();
  const [selected, setSelected] = useState<Scenario["id"]>("found");
  const [error, setError] = useState("");
  const [view, setView] = useState<"card" | "json">("card");
  const [stage, setStage] = useState(0); // 0 대기, 1~3 진행
  const [spike, setSpike] = useState(0);
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);
  const scenario = SCENARIOS.find((s) => s.id === selected)!;
  const sending = stage > 0;

  useEffect(() => {
    const ids = timers.current;
    return () => ids.forEach(clearTimeout);
  }, []);

  const later = (fn: () => void, ms: number) => {
    timers.current.push(setTimeout(fn, ms));
  };

  const send = async () => {
    setError("");
    setStage(1);
    SPIKE.forEach((_, i) => later(() => setSpike(i + 1), 160 * (i + 1)));
    try {
      await start({ fake: scenario.id });
    } catch (e) {
      setStage(0);
      setSpike(0);
      setError(`에이전트 서버에 조사를 시작하지 못했어요. ${e instanceof Error ? e.message : ""}`);
      return;
    }
    setStage(2);
    later(() => setStage(3), 700);
    later(() => router.push("/investigate"), 1300);
  };

  const a = ALERT;
  const preview = JSON.stringify({ alert: null, fake: scenario.id }, null, 2);
  const firing = spike >= 3;
  const level = SPIKE[Math.max(spike - 1, 0)];
  const currentRate = spike > 0 ? level : 1.2;

  return (
    <div>
      <div className="flex items-start justify-between gap-4 animate-fade-up">
        <div>
          <h1 className="text-[28px] font-semibold tracking-tight">데모 시작</h1>
          <p className="mt-2 text-[15px] text-slate-500">
            실제로는 모니터링 웹훅이 에이전트를 자동으로 깨운다. 데모에서는 아래 버튼이 에이전트 서버에 조사를 시작시킨다.
          </p>
        </div>
        <div
          className={`flex shrink-0 items-center gap-2 rounded-full border px-3 py-1.5 text-[13px] transition-colors ${
            firing
              ? "border-red-200 bg-red-50 text-red-700"
              : "border-slate-200 bg-white text-slate-600"
          }`}
        >
          <span
            className={`h-2 w-2 rounded-full ${
              firing ? "animate-pulse bg-red-500" : "bg-emerald-500"
            }`}
          />
          {firing ? "이상 감지" : "모니터링 정상"}
          <span className="tabular-nums text-slate-400">· 5xx {currentRate.toFixed(1)}%</span>
        </div>
      </div>

      <div className="mt-8 grid gap-6 md:grid-cols-2">
        <section className="rounded-lg border border-slate-200 bg-white p-7">
          <h2 className="text-[13px] font-semibold text-slate-500">시나리오 고르기</h2>
          <div className="mt-5 space-y-3" role="radiogroup" aria-label="시나리오">
            {SCENARIOS.map((s) => {
              const on = s.id === selected;
              return (
                <button
                  key={s.id}
                  role="radio"
                  aria-checked={on}
                  disabled={sending}
                  onClick={() => setSelected(s.id)}
                  className={`flex w-full items-start gap-3 rounded-lg px-5 py-4 text-left transition-colors disabled:cursor-not-allowed ${
                    on
                      ? "border border-slate-900 bg-slate-50"
                      : "border border-slate-200 bg-white hover:border-slate-400"
                  }`}
                >
                  <span
                    className={`mt-1 grid h-4 w-4 shrink-0 place-items-center rounded-full border ${
                      on ? "border-slate-900" : "border-slate-300"
                    }`}
                  >
                    {on && <span className="h-2 w-2 rounded-full bg-slate-900" />}
                  </span>
                  <span>
                    <span className={on ? "font-semibold" : "text-slate-600"}>
                      {s.title}
                    </span>
                    {s.detail && (
                      <span className="mt-1 block text-sm text-slate-500">
                        {s.detail}
                      </span>
                    )}
                  </span>
                </button>
              );
            })}
          </div>

          <button
            onClick={send}
            disabled={sending}
            className="mt-6 w-full rounded-md bg-slate-900 py-4 text-[15px] font-semibold text-white transition-colors hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {sending ? "알림 보내는 중…" : "알림 발생 (조사 시작)"}
          </button>
          {error && <p className="mt-3 text-sm text-red-600">{error}</p>}

          {sending && (
            <ol className="mt-5 space-y-3">
              {STAGES.map((s, i) => {
                const done = stage > i + 1;
                const active = stage === i + 1;
                return (
                  <li
                    key={s.label}
                    className={`animate-fade-up flex items-center gap-3 text-sm ${
                      stage >= i + 1 ? "" : "hidden"
                    }`}
                  >
                    <span className="grid h-5 w-5 place-items-center">
                      {done ? (
                        <Check size={15} strokeWidth={3} className="text-emerald-600" />
                      ) : active ? (
                        <Loader2 size={15} className="animate-spin text-slate-500" />
                      ) : null}
                    </span>
                    <span className={done ? "text-slate-500" : "font-medium"}>
                      {s.label}
                    </span>
                    <span className="font-mono text-xs text-slate-400">{s.detail}</span>
                  </li>
                );
              })}
            </ol>
          )}
        </section>

        <section className="rounded-lg border border-slate-200 bg-white p-7">
          <div className="flex items-center justify-between">
            <h2 className="text-[13px] font-semibold text-slate-500">
              보낼 알림 미리보기
            </h2>
            <div className="flex rounded-md border border-slate-200 p-0.5 text-xs">
              {(["card", "json"] as const).map((v) => (
                <button
                  key={v}
                  onClick={() => setView(v)}
                  className={`rounded px-2.5 py-1 transition-colors ${
                    view === v
                      ? "bg-slate-900 font-semibold text-white"
                      : "text-slate-500 hover:text-slate-900"
                  }`}
                >
                  {v === "card" ? "알림 카드" : "JSON"}
                </button>
              ))}
            </div>
          </div>

          {view === "json" ? (
            <>
            <p className="mt-5 text-xs text-slate-500">POST /investigate 로 보내는 내용 (alert 를 비우면 서버의 예시 알림을 쓴다)</p>
            <pre className="mt-5 whitespace-pre-wrap rounded-md border border-dashed border-slate-300 bg-slate-50 p-5 font-mono text-[13px] leading-7 text-slate-700">
              {preview}
            </pre>
            </>
          ) : (
            <div
              className={`mt-5 rounded-lg border p-5 transition-colors ${
                firing ? "border-red-300 bg-red-50/40" : "border-slate-200"
              }`}
            >
              <div className="flex items-center gap-2 text-xs">
                <span
                  className={`rounded px-1.5 py-0.5 font-bold ${
                    firing
                      ? "bg-red-600 text-white"
                      : "border border-slate-300 text-slate-500"
                  }`}
                >
                  {firing ? "FIRING" : "대기"}
                </span>
                <span className="text-slate-500">{a.source}</span>
                <span className="ml-auto tabular-nums text-slate-400">
                  {firing ? a.value : "—"}
                </span>
              </div>
              <h3 className="mt-3 text-lg font-semibold">{a.service} 주문 실패 급증</h3>
              <p className="mt-1 text-sm text-slate-500">{a.rule}</p>
              <div className="mt-5 border-t border-slate-200/70 pt-4">
                <ErrorChart spike={spike} />
              </div>
            </div>
          )}
        </section>
      </div>

      <section className="mt-8 rounded-lg border border-slate-200 bg-white p-7">
        <h2 className="text-[13px] font-semibold text-slate-500">최근 알림</h2>
        <table className="mt-4 w-full text-left text-sm">
          <thead>
            <tr className="border-b border-slate-200 text-slate-500">
              <th className="px-3 py-3 font-medium">시각</th>
              <th className="px-3 py-3 font-medium">알림</th>
              <th className="px-3 py-3 font-medium">심각도</th>
              <th className="px-3 py-3 font-medium">처리 경로</th>
              <th className="px-3 py-3 font-medium">상태</th>
            </tr>
          </thead>
          <tbody>
            {RECENT.map((r) => (
              <tr
                key={r.time}
                className="border-b border-slate-100 transition-colors last:border-0 hover:bg-slate-50"
              >
                <td className="px-3 py-4 tabular-nums">{r.time}</td>
                <td className="px-3 py-4">{r.name}</td>
                <td className="px-3 py-4">
                  <span
                    className={`inline-block rounded border px-1.5 py-0.5 text-xs font-bold ${
                      r.sev === "P1"
                        ? "border-red-600 text-red-600"
                        : "border-slate-300 font-medium text-slate-500"
                    }`}
                  >
                    {r.sev}
                  </span>
                </td>
                <td className="px-3 py-4">{r.route}</td>
                <td className="px-3 py-4">
                  {r.status.includes("→") ? (
                    <Link
                      href="/investigate"
                      className="text-slate-900 underline underline-offset-2"
                    >
                      {r.status}
                    </Link>
                  ) : (
                    <span className="text-slate-500">{r.status}</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
