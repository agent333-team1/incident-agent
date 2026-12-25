"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Check } from "lucide-react";
import { RunProvider, useRun } from "@/lib/run";

const STEPS = [
  { href: "/", label: "알림" },
  { href: "/investigate", label: "조사" },
  { href: "/analysis", label: "원인 분석" },
  { href: "/approval", label: "승인" },
  { href: "/recovery", label: "복구 확인" },
  { href: "/report", label: "보고서" },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <RunProvider>
      <Shell>{children}</Shell>
    </RunProvider>
  );
}

const CONNECTION = {
  idle: { dot: "bg-slate-300", text: "조사 없음" },
  connecting: { dot: "bg-amber-400 animate-pulse", text: "연결 중" },
  open: { dot: "bg-emerald-500 animate-pulse", text: "받는 중" },
  reconnecting: { dot: "bg-amber-400 animate-pulse", text: "다시 연결 중" },
  done: { dot: "bg-slate-400", text: "끝남" },
  lost: { dot: "bg-red-500", text: "연결 끊김" },
} as const;

function RunBadge() {
  const { runId, connection } = useRun();
  const c = CONNECTION[connection];
  return (
    <span className="inline-flex items-center gap-1.5 rounded border border-slate-300 px-1.5 py-0.5 text-[11px] text-slate-500">
      <span className={`h-1.5 w-1.5 rounded-full ${c.dot}`} />
      {runId ? `${runId} · ${c.text}` : "에이전트 서버 연결 전"}
    </span>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const inHistory = pathname.startsWith("/history");
  const inRunbook = pathname.startsWith("/runbook");
  const inFlow = !inHistory && !inRunbook; // 장애 처리 단계 화면 (위에 단계 줄을 보여 준다)
  const current = STEPS.findIndex((s) =>
    s.href === "/" ? pathname === "/" : pathname.startsWith(s.href),
  );

  return (
    <>
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-14 max-w-[1180px] items-center justify-between px-8">
          <div className="flex items-center gap-3">
            <span className="grid h-6 w-6 place-items-center rounded bg-slate-900 text-[11px] font-bold text-white">
              E
            </span>
            <span className="text-[15px] font-semibold tracking-tight">
              오류 대응 에이전트
            </span>
            <RunBadge />
          </div>
          <div className="flex items-center gap-7 text-[13px]">
            <nav className="flex gap-6">
              <Link
                href="/"
                className={`py-[18px] transition-colors ${
                  inFlow
                    ? "border-b-2 border-slate-900 font-semibold"
                    : "text-slate-500 hover:text-slate-900"
                }`}
              >
                장애 처리
              </Link>
              <Link
                href="/history"
                className={`py-[18px] transition-colors ${
                  inHistory
                    ? "border-b-2 border-slate-900 font-semibold"
                    : "text-slate-500 hover:text-slate-900"
                }`}
              >
                과거 장애 기록
              </Link>
              <Link
                href="/runbook"
                className={`py-[18px] transition-colors ${
                  inRunbook
                    ? "border-b-2 border-slate-900 font-semibold"
                    : "text-slate-500 hover:text-slate-900"
                }`}
              >
                RunBook
              </Link>
            </nav>
            <span className="text-slate-500">승인 담당 · [온콜 담당자]</span>
          </div>
        </div>
        {inFlow && (
          <div className="border-t border-slate-100">
            <ol className="mx-auto flex max-w-[1180px] items-center overflow-x-auto px-8 py-3">
              {STEPS.map((s, i) => {
                const done = current > i;
                const active = current === i;
                return (
                  <li
                    key={s.href}
                    className="flex flex-1 items-center last:flex-none"
                  >
                    <Link
                      href={s.href}
                      className="group flex items-center gap-2 whitespace-nowrap"
                    >
                      <span
                        className={`grid h-5 w-5 place-items-center rounded-full text-[11px] font-semibold transition-colors ${
                          active
                            ? "bg-slate-900 text-white"
                            : done
                              ? "border border-slate-900 text-slate-900"
                              : "border border-slate-300 text-slate-400 group-hover:border-slate-500"
                        }`}
                      >
                        {done ? <Check size={11} strokeWidth={3} /> : i + 1}
                      </span>
                      <span
                        className={`text-[13px] ${
                          active
                            ? "font-semibold text-slate-900"
                            : done
                              ? "text-slate-700"
                              : "text-slate-400"
                        }`}
                      >
                        {s.label}
                      </span>
                    </Link>
                    {i < STEPS.length - 1 && (
                      <span
                        className={`mx-3 h-px min-w-6 flex-1 ${
                          done ? "bg-slate-900" : "bg-slate-200"
                        }`}
                      />
                    )}
                  </li>
                );
              })}
            </ol>
          </div>
        )}
      </header>
      <main className="mx-auto w-full max-w-[1180px] flex-1 px-8 py-10">
        {children}
      </main>
    </>
  );
}
