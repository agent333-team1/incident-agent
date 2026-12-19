"use client";

import { useEffect, useState } from "react";
import { type Chart, hm } from "@/lib/agent";

/** 숫자가 0에서 목표값까지 올라가는 효과 (타이머 기반) */
function useCountUp(target: number, ms = 900) {
  const [step, setStep] = useState(0);
  const steps = Math.round(ms / 30);
  useEffect(() => {
    if (step >= steps) return;
    const id = setTimeout(() => setStep((x) => x + 1), 30);
    return () => clearTimeout(id);
  }, [step, steps]);
  const p = Math.min(step / steps, 1);
  return target * (1 - Math.pow(1 - p, 3));
}

function useMounted() {
  const [m, setM] = useState(false);
  useEffect(() => {
    const id = setTimeout(() => setM(true), 30);
    return () => clearTimeout(id);
  }, []);
  return m;
}

function Gauge({ label, value, warn }: { label: string; value: number; warn: number }) {
  const n = useCountUp(value);
  const hot = value >= warn;
  return (
    <div>
      <div className="flex items-baseline justify-between">
        <span className="text-xs text-slate-500">{label}</span>
        <span
          className={`text-xl font-semibold tabular-nums ${
            hot ? "text-red-600" : "text-slate-900"
          }`}
        >
          {n.toFixed(1)}%
        </span>
      </div>
      <div className="relative mt-1.5 h-2 rounded-full bg-slate-100">
        <div
          className={`h-full rounded-full ${hot ? "bg-red-500" : "bg-slate-700"}`}
          style={{ width: `${n}%` }}
        />
        <span
          className="absolute -top-1 h-4 w-px bg-slate-400"
          style={{ left: `${warn}%` }}
          title={`경고 ${warn}%`}
        />
      </div>
      <p className="mt-1 text-right text-[11px] text-slate-400">경고선 {warn}%</p>
    </div>
  );
}

function DeployMarker({ at, label }: { at: string; label: string }) {
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="h-[11px] w-[11px] rounded-full border-2 border-slate-900 bg-white" />
      <b className="tabular-nums">{hm(at)}</b>
      <span className="text-slate-600">{label}</span>
    </div>
  );
}

function Ratio({ parts }: { parts: { label: string; pct: number }[] }) {
  const mounted = useMounted();
  return (
    <div>
      <div className="flex h-2.5 overflow-hidden rounded-full bg-slate-100">
        {parts.map((p, i) => (
          <div
            key={p.label}
            className={`h-full transition-[width] duration-[900ms] ease-out ${
              i === 0 ? "bg-slate-800" : "bg-slate-300"
            }`}
            style={{ width: mounted ? `${p.pct}%` : "0%" }}
          />
        ))}
      </div>
      <div className="mt-2 flex justify-between text-xs">
        {parts.map((p, i) => (
          <span key={p.label} className={i === 0 ? "font-semibold" : "text-slate-500"}>
            {p.label} <span className="tabular-nums">{p.pct}%</span>
          </span>
        ))}
      </div>
    </div>
  );
}

function LogLines({ lines }: { lines: string[] }) {
  const [shown, setShown] = useState(0);
  useEffect(() => {
    if (shown >= lines.length) return;
    const id = setTimeout(() => setShown((n) => n + 1), 320);
    return () => clearTimeout(id);
  }, [shown, lines.length]);
  return (
    <div className="rounded-md bg-slate-100 p-2.5 font-mono text-[11px] leading-5 text-slate-700">
      {lines.slice(0, shown).map((l) => (
        <p key={l} className="animate-fade-up break-all">
          <span className="mr-1.5 text-red-600">●</span>
          {l}
        </p>
      ))}
      {shown < lines.length && <p className="animate-pulse text-slate-400">▍</p>}
    </div>
  );
}

function Spark({ points, label }: { points: number[]; label: string }) {
  const mounted = useMounted();
  const w = 220;
  const h = 44;
  const min = Math.min(...points) * 0.8;
  const max = Math.max(...points) * 1.2 || 1; // 모두 0 이어도 나누기 오류가 나지 않게
  const xy = points.map((p, i) => [
    (i / Math.max(points.length - 1, 1)) * w,
    h - ((p - min) / (max - min)) * h,
  ]);
  const d = xy.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  return (
    <div>
      <div className="flex items-baseline justify-between text-xs">
        <span className="text-slate-500">{label}</span>
        <span className="font-semibold tabular-nums text-slate-900">{points[points.length - 1]}</span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="mt-2 w-full" aria-hidden>
        <rect x="0" y={h * 0.25} width={w} height={h * 0.5} fill="#f1f5f9" />
        <path
          d={d}
          fill="none"
          stroke="#334155"
          strokeWidth="1.8"
          strokeLinejoin="round"
          pathLength={1}
          strokeDasharray={1}
          style={{
            strokeDashoffset: mounted ? 0 : 1,
            transition: "stroke-dashoffset 0.9s ease-out",
          }}
        />
      </svg>
    </div>
  );
}

export function ResultViz({ viz }: { viz: Chart }) {
  switch (viz.kind) {
    case "gauge":
      return <Gauge {...viz} />;
    case "deploy":
      return <DeployMarker {...viz} />;
    case "ratio":
      return <Ratio parts={viz.parts} />;
    case "log":
      return <LogLines lines={viz.lines} />;
    case "spark":
      return <Spark {...viz} />;
  }
}
