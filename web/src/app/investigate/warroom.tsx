"use client";

import { useEffect, useRef } from "react";
import { FEED, HYPOTHESES, type Speaker } from "./data";
import { useTypewriter } from "./typewriter";

const AVATAR: Record<Speaker, { c: string; l: string }> = {
  Router: { c: "bg-slate-900", l: "R" },
  App: { c: "bg-blue-500", l: "A" },
  DB: { c: "bg-violet-500", l: "D" },
  Infra: { c: "bg-emerald-500", l: "I" },
  지휘관: { c: "bg-slate-500", l: "지" },
};

function valueAt(pts: number[][], t: number) {
  let v = pts[0][1];
  for (const [at, val] of pts) if (at <= t) v = val;
  return v;
}

function clock(t: number, secondsPerTick: number) {
  const s = 13 * 60 + t * secondsPerTick;
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `02:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

function Message({ m }: { m: (typeof FEED)[number] }) {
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
          <b className="font-semibold text-slate-600">
            {m.from === "Router" || m.from === "지휘관" ? m.from : `${m.from} 담당`}
          </b>{" "}
          <span className="tabular-nums">{clock(m.at, 7)}</span>
        </p>
        <p className="mt-0.5 rounded-lg bg-slate-50 px-3 py-2 text-[13px] leading-5 text-slate-800">
          {m.text.slice(0, n)}
          {typing && <span className="animate-pulse text-slate-400">▍</span>}
        </p>
      </div>
    </div>
  );
}

function TypingHint({ from }: { from: Speaker }) {
  const a = AVATAR[from];
  return (
    <div className="flex items-center gap-2.5 text-[11px] text-slate-400">
      <span
        className={`grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] font-bold text-white opacity-60 ${a.c}`}
      >
        {a.l}
      </span>
      <span className="inline-flex items-end gap-0.5">
        {[0, 150, 300].map((d) => (
          <span
            key={d}
            className="h-1 w-1 animate-bounce rounded-full bg-slate-400"
            style={{ animationDelay: `${d}ms` }}
          />
        ))}
      </span>
    </div>
  );
}

export function WarRoom({ t }: { t: number }) {
  const shown = FEED.filter((m) => m.at <= t);
  const upcoming = FEED.find((m) => m.at === t + 1);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight, behavior: "smooth" });
  }, [shown.length]);

  const rows = HYPOTHESES.map((h) => ({
    ...h,
    v: valueAt(h.pts, t),
    out: h.excludedAt !== undefined && t >= h.excludedAt,
  }));
  const topV = Math.max(...rows.map((r) => r.v));

  return (
    <div className="grid gap-6 md:grid-cols-2">
      <section className="rounded-lg border border-slate-200 bg-white p-6">
        <div className="flex items-center justify-between">
          <h2 className="text-[13px] font-semibold text-slate-500">원인 후보 의심도</h2>
          <span className="text-[11px] text-slate-400">증거가 나올 때마다 바뀜</span>
        </div>
        <ul className="mt-5 space-y-4">
          {rows.map((r) => {
            const lead = !r.out && r.v === topV && t >= 4;
            return (
              <li key={r.name}>
                <div className="flex items-center justify-between text-sm">
                  <span className="flex items-center gap-2">
                    <span className={r.out ? "text-slate-400 line-through" : "font-medium"}>
                      {r.name}
                    </span>
                    <span className="rounded border border-slate-200 px-1 py-0.5 text-[10px] text-slate-400">
                      {r.tag}
                    </span>
                  </span>
                  <span className="flex items-center gap-2">
                    {r.out && (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-500">
                        배제
                      </span>
                    )}
                    {lead && t >= 6 && (
                      <span className="animate-fade-up rounded bg-red-50 px-1.5 py-0.5 text-[11px] font-semibold text-red-600">
                        유력
                      </span>
                    )}
                    <span
                      className={`w-9 text-right text-sm tabular-nums ${
                        r.out ? "text-slate-400" : lead ? "font-bold text-red-600" : "text-slate-700"
                      }`}
                    >
                      {r.v}%
                    </span>
                  </span>
                </div>
                <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-100">
                  <div
                    className={`h-full rounded-full transition-[width] duration-700 ease-out ${
                      r.out ? "bg-slate-300" : lead ? "bg-red-500" : "bg-slate-700"
                    }`}
                    style={{ width: `${r.v}%` }}
                  />
                </div>
              </li>
            );
          })}
        </ul>
      </section>

      <section className="flex flex-col rounded-lg border border-slate-200 bg-white p-6">
        <div className="flex items-center justify-between">
          <h2 className="text-[13px] font-semibold text-slate-500">에이전트 대화</h2>
          <span className="text-[11px] text-slate-400">담당끼리 주고받는 내용</span>
        </div>
        <div
          ref={box}
          className="mt-4 h-[290px] space-y-3.5 overflow-y-auto pr-1"
        >
          {shown.length === 0 && (
            <p className="pt-10 text-center text-sm text-slate-400">
              알림을 받았어요. 곧 시작합니다…
            </p>
          )}
          {shown.map((m) => (
            <Message key={m.text} m={m} />
          ))}
          {upcoming && <TypingHint from={upcoming.from} />}
        </div>
      </section>
    </div>
  );
}
