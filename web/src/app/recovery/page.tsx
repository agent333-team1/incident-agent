"use client";

import { useEffect, useState } from "react";
import { Check, Loader2, X } from "lucide-react";
import { Btn, Card, ExampleBadge, LinkBtn, PageHead } from "@/components/ui";
import { NoRun, Waiting } from "@/components/RunState";
import { type MetricChange, hm } from "@/lib/agent";
import { useRun } from "@/lib/run";

const W = 520;
const H = 130;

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

/** 복구 전후 그래프. applied_index 위치에 "복구 실행" 선을 긋는다 */
function MetricChart({ m, shown, appliedAt }: { m: MetricChange; shown: number; appliedAt?: string }) {
  const all = m.points;
  const cut = m.applied_index ?? 0;
  const n = Math.max(all.length - 1, 1);
  const yMax = Math.max(...all, m.limit) * 1.1 || 1;
  const series = all.slice(0, cut + 1 + shown);
  const xy = (v: number, i: number) => [(i / n) * W, H - (v / yMax) * H] as const;
  const d = series
    .map((v, i) => {
      const [x, y] = xy(v, i);
      return `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const cutX = (cut / n) * W;
  const ty = H - (m.limit / yMax) * H;
  const last = series[series.length - 1];
  const [lx, ly] = xy(last, series.length - 1);
  const ok = last <= m.limit;
  return (
    <svg viewBox={`0 0 ${W} ${H + 18}`} className="w-full overflow-visible" aria-hidden>
      <line x1="0" x2={W} y1={ty} y2={ty} stroke="#cbd5e1" strokeDasharray="4 4" />
      <text x={W} y={ty - 5} textAnchor="end" className="fill-slate-400 text-[10px]">
        정상 기준 {m.limit}
        {m.unit}
      </text>
      {m.applied_index !== null && (
        <>
          <line x1={cutX} x2={cutX} y1="0" y2={H} stroke="#0f172a" strokeDasharray="3 3" />
          <text x={cutX + 6} y="10" className="fill-slate-700 text-[10px] font-semibold">
            복구 실행{appliedAt ? ` ${appliedAt}` : ""}
          </text>
        </>
      )}
      <path d={d} fill="none" stroke={ok ? "#059669" : "#dc2626"} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={lx} cy={ly} r="4" fill={ok ? "#059669" : "#dc2626"} />
    </svg>
  );
}

function Metric({ m, measuring, appliedAt }: { m: MetricChange; measuring: boolean; appliedAt?: string }) {
  const value = useTween(m.before, m.after, measuring);
  const after = m.points.length - 1 - (m.applied_index ?? 0);
  const [shown, setShown] = useState(0);
  useEffect(() => {
    if (!measuring || shown >= after) return;
    const id = setTimeout(() => setShown((x) => x + 1), 260);
    return () => clearTimeout(id);
  }, [measuring, shown, after]);
  const ok = m.after <= m.limit;
  return (
    <div className="text-sm">
      <div className="flex items-baseline justify-between">
        <b>{m.name}</b>
        <span className="tabular-nums text-slate-500">
          {m.before}
          {m.unit} →{" "}
          <b className={`text-lg ${measuring ? (ok ? "text-emerald-600" : "text-red-600") : "text-slate-400"}`}>
            {value.toFixed(1)}
            {m.unit}
          </b>
        </span>
      </div>
      {m.points.length > 1 && (
        <div className="mt-4 rounded-md border border-slate-200 p-4">
          <p className="mb-2 text-xs text-slate-500">{m.name} · 복구 전후</p>
          <MetricChart m={m} shown={shown} appliedAt={appliedAt} />
        </div>
      )}
    </div>
  );
}

export default function RecoveryPage() {
  const { runId, last } = useRun();
  const checked = last("recovery_checked");
  const logCount = checked?.log.length ?? 0;
  // 연출: 실행 기록이 하나씩 나타난 뒤 지표를 다시 읽는다
  const [s, setS] = useState(0);
  const total = logCount + 2;
  useEffect(() => {
    if (!checked || s >= total) return;
    const id = setTimeout(() => setS((x) => x + 1), s === 0 ? 300 : 850);
    return () => clearTimeout(id);
  }, [checked, s, total]);

  if (!runId) return <NoRun />;
  if (!checked) {
    if (last("finished") && !last("approval_decided"))
      return <Waiting text="복구를 실행하지 않은 조사예요." back={{ href: "/report", label: "보고서 보기" }} />;
    return <Waiting text="승인된 복구안을 실행하고 지표를 다시 확인하는 중이에요…" back={{ href: "/approval", label: "승인 화면 보기" }} />;
  }

  const measuring = s >= logCount;
  const finished = s >= total;
  const appliedAt = checked.log.find((l) => l.text.startsWith("실행"))?.at;

  return (
    <div>
      <PageHead eyebrow="복구 확인" sub="실행 뒤 같은 지표를 다시 읽어서 정말 정상으로 돌아왔는지 확인한다" />
      <div className="grid items-start gap-6 lg:grid-cols-[400px_1fr]">
        <Card title="실행 기록">
          <ol className="space-y-4 pt-1">
            {checked.log.map((l, i) => {
              if (s < i + 1) return null;
              const done = s >= i + 2;
              return (
                <li key={`${l.at}-${l.text}`} className="animate-fade-up flex items-start gap-3 text-sm">
                  <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center">
                    {done ? (
                      <Check size={15} strokeWidth={3} className="text-emerald-600" />
                    ) : (
                      <Loader2 size={15} className="animate-spin text-slate-400" />
                    )}
                  </span>
                  <span>
                    <span className="mr-2 tabular-nums text-slate-400">{hm(l.at)}</span>
                    {l.text}
                  </span>
                </li>
              );
            })}
          </ol>
        </Card>

        <Card title="지표 비교 (복구 전 → 후)">
          <div className="space-y-6">
            {checked.metrics.map((m) => (
              <Metric key={m.name} m={m} measuring={measuring} appliedAt={appliedAt && hm(appliedAt)} />
            ))}
          </div>
        </Card>
      </div>

      <div
        className={`mt-6 flex items-center justify-between gap-6 rounded-lg border bg-white p-6 transition-colors duration-500 ${
          finished ? (checked.recovered ? "border-emerald-500" : "border-red-500") : "border-slate-200"
        }`}
      >
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            {!finished ? (
              <>
                <Loader2 size={18} className="animate-spin text-slate-400" />
                <span className="text-slate-500">지표 확인 중…</span>
              </>
            ) : checked.recovered ? (
              <>
                <Check size={20} strokeWidth={3} className="animate-fade-up text-emerald-600" />
                지표 정상 · 복구 완료
                {checked.example && <ExampleBadge />}
              </>
            ) : (
              <>
                <X size={20} strokeWidth={3} className="animate-fade-up text-red-600" />
                지표가 아직 정상이 아님
              </>
            )}
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            정상이 아니면 사람 입력 없이 자동으로 재조사에 들어간다 (재조사 2회 한도에 포함)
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
