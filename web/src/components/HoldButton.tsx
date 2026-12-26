"use client";

import { useEffect, useRef, useState } from "react";

/** 길게 눌러야 실행되는 버튼 (위험한 조치의 실수 방지) */
export function HoldButton({
  children,
  onConfirm,
  ms = 1000,
}: {
  children: React.ReactNode;
  onConfirm: () => void;
  ms?: number;
}) {
  const [p, setP] = useState(0);
  const [done, setDone] = useState(false);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const startedAt = useRef(0);

  const stop = () => {
    if (timer.current) clearInterval(timer.current);
    timer.current = null;
  };
  useEffect(() => stop, []);

  const start = () => {
    if (timer.current || done) return;
    startedAt.current = Date.now();
    timer.current = setInterval(() => {
      const v = Math.min((Date.now() - startedAt.current) / ms, 1);
      setP(v);
      if (v >= 1) {
        stop();
        setDone(true);
        onConfirm();
      }
    }, 16);
  };
  const cancel = () => {
    if (done) return;
    stop();
    setP(0);
  };

  return (
    <button
      type="button"
      onPointerDown={start}
      onPointerUp={cancel}
      onPointerLeave={cancel}
      onPointerCancel={cancel}
      onKeyDown={(e) => {
        if ((e.key === "Enter" || e.key === " ") && !e.repeat) {
          e.preventDefault();
          start();
        }
      }}
      onKeyUp={cancel}
      className="relative touch-none select-none overflow-hidden rounded-md bg-slate-900 px-5 py-2.5 text-sm font-semibold text-white"
    >
      <span
        className="absolute inset-y-0 left-0 bg-slate-600"
        style={{ width: `${p * 100}%` }}
      />
      <span className="relative">
        {done ? "실행 중…" : p > 0 ? "계속 누르세요…" : children}
      </span>
    </button>
  );
}

/** 승인 대기 시간이 흐르는 표시 */
/** since: 기다리기 시작한 시각. 주면 화면을 연 때가 아니라 그때부터 센다 */
export function WaitTimer({ label = "승인 대기", since }: { label?: string; since?: string }) {
  const [start] = useState(() => (since ? new Date(since).getTime() : Date.now()));
  const [now, setNow] = useState(start);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const s = Math.max(0, Math.floor((now - start) / 1000));
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-800">
      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-500" />
      {label}
      <b className="tabular-nums">
        {String(Math.floor(s / 60)).padStart(2, "0")}:{String(s % 60).padStart(2, "0")}
      </b>
    </span>
  );
}
