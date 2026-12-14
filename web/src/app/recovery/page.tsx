"use client";

import { useEffect, useState } from "react";
import { Check, Loader2 } from "lucide-react";
import { Btn, Card, LinkBtn, PageHead } from "@/components/ui";

const LOG = [
  { at: "02:22", text: "승인 받음 · [승인자]" },
  { at: "02:22", text: "되돌리기 준비 · 예: 정리 대상 목록 백업" },
  { at: "02:23", text: "[승인된 복구안] 실행 · 예: 오래된 로그 정리" },
  { at: "02:28", text: "지표 다시 확인 (5분 뒤)" },
];

// 5xx 비율(%) — 앞쪽 6개는 복구 전, 뒤쪽은 복구 후
const PRE = [18.2, 18.9, 18.5, 18.8, 18.6, 18.9];
const POST = [14.1, 8.3, 3.2, 1.2, 0.5, 0.2, 0.1, 0.1];
const W = 520;
const H = 130;
const YMAX = 20;

function useTween(from: number, to: number, start: boolean, ms = 1500) {
  const [i, setI] = useState(0);
  const steps = Math.round(ms / 30);
  useEffect(() => {
    if (!start || i >= steps) return;
    const id = setTimeout(() => setI((x) => x + 1), 30);
    return () => clearTimeout(id);
  }, [start, i, steps]);
  const p = start ? Math.min(i / steps, 1) : 0;
  return from + (to - from) * (1 - Math.pow(1 - p, 3));
}

function RecoveryChart({ shown }: { shown: number }) {
  const all = [...PRE, ...POST];
  const n = all.length - 1;
  const series = all.slice(0, PRE.length + shown);
  const xy = (v: number, i: number) => [(i / n) * W, H - (v / YMAX) * H] as const;
  const d = series
    .map((v, i) => {
      const [x, y] = xy(v, i);
      return `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const cutX = (PRE.length - 1) / n * W;
  const ty = H - (5 / YMAX) * H;
  const last = series[series.length - 1];
  const [lx, ly] = xy(last, series.length - 1);
  const ok = last <= 5;
  return (
    <svg viewBox={`0 0 ${W} ${H + 18}`} className="w-full overflow-visible" aria-hidden>
      <line x1="0" x2={W} y1={ty} y2={ty} stroke="#cbd5e1" strokeDasharray="4 4" />
      <text x={W} y={ty - 5} textAnchor="end" className="fill-slate-400 text-[10px]">
        임계 5%
      </text>
      <line x1={cutX} x2={cutX} y1="0" y2={H} stroke="#0f172a" strokeDasharray="3 3" />
      <text x={cutX + 6} y="10" className="fill-slate-700 text-[10px] font-semibold">
        복구 실행 02:23
      </text>
      <path
        d={d}
        fill="none"
        stroke={ok ? "#059669" : "#dc2626"}
        strokeWidth="2"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      <circle cx={lx} cy={ly} r="4" fill={ok ? "#059669" : "#dc2626"} />
    </svg>
  );
}

export default function RecoveryPage() {
  const [s, setS] = useState(0);
  useEffect(() => {
    if (s >= 7) return;
    const id = setTimeout(() => setS((x) => x + 1), s === 0 ? 300 : 850);
    return () => clearTimeout(id);
  }, [s]);

  const measuring = s >= 4;
  const disk = useTween(99.8, 60, measuring);
  const rate = useTween(18.9, 0, measuring);

  const [shown, setShown] = useState(0);
  useEffect(() => {
    if (!measuring || shown >= POST.length) return;
    const id = setTimeout(() => setShown((x) => x + 1), 260);
    return () => clearTimeout(id);
  }, [measuring, shown]);

  const finished = s >= 7;

  return (
    <div>
      <PageHead
        eyebrow="복구 확인"
        sub="실행 뒤 같은 지표를 다시 읽어서 정말 정상으로 돌아왔는지 확인한다"
      />
      <div className="grid items-start gap-6 lg:grid-cols-[400px_1fr]">
        <Card title="실행 기록">
          <ol className="space-y-4 pt-1">
            {LOG.map((l, i) => {
              const visible = s >= i + 1;
              const done = s >= i + 2;
              if (!visible) return null;
              return (
                <li key={l.text} className="animate-fade-up flex items-start gap-3 text-sm">
                  <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center">
                    {done ? (
                      <Check size={15} strokeWidth={3} className="text-emerald-600" />
                    ) : (
                      <Loader2 size={15} className="animate-spin text-slate-400" />
                    )}
                  </span>
                  <span>
                    <span className="mr-2 tabular-nums text-slate-400">{l.at}</span>
                    {l.text}
                  </span>
                </li>
              );
            })}
          </ol>
        </Card>

        <Card title="지표 비교 (복구 전 → 후)">
          <div className="text-sm">
            <div className="flex items-baseline justify-between">
              <b>db-1 디스크</b>
              <span className="tabular-nums text-slate-500">
                99.8% →{" "}
                <b className={`text-lg ${measuring ? "text-slate-900" : "text-slate-400"}`}>
                  {disk.toFixed(1)}%
                </b>
              </span>
            </div>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100">
              <div
                className={`h-full rounded-full ${disk > 90 ? "bg-red-500" : "bg-slate-700"}`}
                style={{ width: `${disk}%` }}
              />
            </div>

            <div className="mt-5 flex items-baseline justify-between">
              <b>주문 API 5xx 비율</b>
              <span className="tabular-nums text-slate-500">
                [예시 수치] →{" "}
                <b className={`text-lg ${rate <= 5 && measuring ? "text-emerald-600" : "text-slate-900"}`}>
                  {rate.toFixed(1)}%
                </b>
              </span>
            </div>
            <div className="mt-4 flex items-baseline justify-between">
              <b>DB 쓰기 오류</b>
              <span className="text-slate-500">
                있음 →{" "}
                <b className={s >= 5 ? "text-emerald-600" : "text-slate-400"}>
                  {s >= 5 ? "없음" : "확인 중…"}
                </b>
              </span>
            </div>

            <div className="mt-5 rounded-md border border-slate-200 p-4">
              <p className="mb-2 text-xs text-slate-500">5xx 비율 · 복구 전후</p>
              <RecoveryChart shown={shown} />
            </div>
          </div>
        </Card>
      </div>

      <div
        className={`mt-6 flex items-center justify-between gap-6 rounded-lg border bg-white p-6 transition-colors duration-500 ${
          finished ? "border-emerald-500" : "border-slate-200"
        }`}
      >
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            {finished ? (
              <>
                <Check size={20} strokeWidth={3} className="animate-fade-up text-emerald-600" />
                지표 정상 · 복구 완료
              </>
            ) : (
              <>
                <Loader2 size={18} className="animate-spin text-slate-400" />
                <span className="text-slate-500">지표 확인 중…</span>
              </>
            )}
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            정상이 아니면 사람 입력 없이 자동으로 ② 재조사에 들어간다 (재조사 2회 한도에 포함)
          </p>
        </div>
        {finished ? (
          <LinkBtn href="/report" className="animate-fade-up shrink-0 px-6 py-3">
            보고서 초안 보기 →
          </LinkBtn>
        ) : (
          <Btn disabled className="shrink-0 px-6 py-3">
            확인 중…
          </Btn>
        )}
      </div>
    </div>
  );
}
