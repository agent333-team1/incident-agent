"use client";

// 서버에 있는 조사 전부를 보여 준다. 감시 프로그램이 자동으로 시작한 조사도 여기서 고른다.
// 승인 대기는 맨 위에 빨갛게 둔다. 사람이 승인하지 않으면 복구가 멈춰 있기 때문이다.

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  type InvestigationStatus,
  type InvestigationSummary,
  type Outcome,
  hm,
  md,
  listInvestigations,
} from "@/lib/agent";
import { alertText } from "@/lib/alertText";
import { useRun } from "@/lib/run";

const REFRESH_MS = 5000;

const ORDER: Record<InvestigationStatus, number> = { waiting_approval: 0, running: 1, finished: 2 };

const OUTCOME_LABEL: Record<Outcome, string> = {
  recovered: "복구됨",
  manual: "수동 처리",
  uncertain: "원인 불확실",
  failed: "조사 실패",
};

/** 상태에 맞는 화면. 승인 대기면 바로 승인 화면으로 보낸다 */
function pageFor(item: InvestigationSummary) {
  if (item.status === "waiting_approval") return "/approval";
  if (item.status === "finished") return "/report";
  return "/investigate";
}

function sortItems(items: InvestigationSummary[]) {
  return [...items].sort(
    (a, b) => ORDER[a.status] - ORDER[b.status] || b.started_at.localeCompare(a.started_at),
  );
}

function StatusLabel({ item }: { item: InvestigationSummary }) {
  if (item.status === "waiting_approval") {
    return (
      <span className="inline-flex items-center gap-1.5 font-semibold text-red-600">
        <span className="h-2 w-2 animate-pulse rounded-full bg-red-500" />
        승인 대기
      </span>
    );
  }
  if (item.status === "running") {
    return (
      <span className="inline-flex items-center gap-1.5 text-amber-700">
        <span className="h-2 w-2 rounded-full bg-amber-400" />
        조사 중
      </span>
    );
  }
  const failed = item.outcome === "failed";
  return (
    <span className={`inline-flex items-center gap-1.5 ${failed ? "text-red-600" : "text-slate-500"}`}>
      <span className={`h-2 w-2 rounded-full ${item.outcome === "recovered" ? "bg-emerald-500" : "bg-slate-300"}`} />
      {item.outcome ? OUTCOME_LABEL[item.outcome] : "끝남"}
    </span>
  );
}

export function InvestigationList() {
  const router = useRouter();
  const { runId, follow } = useRun();
  const [items, setItems] = useState<InvestigationSummary[] | null>(null);
  const [example, setExample] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    const load = () =>
      listInvestigations().then(
        (r) => {
          if (!alive) return;
          setItems(sortItems(r.items));
          setExample(r.example);
          setError("");
        },
        (e) => alive && setError(e instanceof Error ? e.message : "조사 목록을 불러오지 못했어요"),
      );
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

  const open = (item: InvestigationSummary) => {
    if (item.run_id !== runId) follow(item.run_id);
    router.push(pageFor(item));
  };

  const waiting = items?.filter((i) => i.status === "waiting_approval").length ?? 0;
  // '자동 감지 / 직접 시작'은 서버가 trigger 를 줄 때만 보여 준다 (#16 에서는 아직 없음)
  const showTrigger = items?.some((i) => i.trigger) ?? false;
  const cols = showTrigger ? 5 : 4;

  return (
    <section className="mt-8 rounded-lg border border-slate-200 bg-white p-7">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-[13px] font-semibold text-slate-500">조사 목록</h2>
        {waiting > 0 && (
          <span className="rounded-full bg-red-600 px-2.5 py-0.5 text-xs font-semibold text-white">
            승인 대기 {waiting}건
          </span>
        )}
        <span className="ml-auto text-xs text-slate-400">
          {REFRESH_MS / 1000}초마다 새로 불러옴
        </span>
      </div>
      <p className="mt-1 text-sm text-slate-500">
        감시 프로그램이 자동으로 시작한 조사와 직접 시작한 조사가 모두 여기에 보인다.
      </p>

      {example && (
        <p className="mt-4 rounded-md border border-dashed border-amber-300 bg-amber-50 px-4 py-2.5 text-[13px] text-amber-800">
          예시 목록입니다. 서버에 조사 목록 창구(<span className="font-mono">GET /investigations</span>, 이슈 #12)가
          생기면 진짜 목록으로 바뀝니다. 예시는 눌러도 열리지 않아요.
        </p>
      )}
      {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

      <table className="mt-4 w-full text-left text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-slate-500">
            <th className="px-3 py-3 font-medium">시각</th>
            <th className="px-3 py-3 font-medium">알림 (증상이 보인 곳)</th>
            {showTrigger && <th className="px-3 py-3 font-medium">시작</th>}
            <th className="px-3 py-3 font-medium">상태</th>
            <th className="px-3 py-3 font-medium">
              <span className="sr-only">열기</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {items === null && !error && (
            <tr>
              <td colSpan={cols} className="px-3 py-6 text-center text-slate-400">
                불러오는 중…
              </td>
            </tr>
          )}
          {items?.length === 0 && (
            <tr>
              <td colSpan={cols} className="px-3 py-6 text-center text-slate-400">
                아직 조사가 없어요
              </td>
            </tr>
          )}
          {items?.map((item) => {
            const current = item.run_id === runId;
            const urgent = item.status === "waiting_approval";
            const text = alertText(item.alert);
            return (
              <tr
                key={item.run_id}
                className={`border-b border-slate-100 transition-colors last:border-0 ${
                  urgent ? "bg-red-50/60 hover:bg-red-50" : "hover:bg-slate-50"
                }`}
              >
                <td className="px-3 py-4 tabular-nums text-slate-600">
                  <span className="block whitespace-nowrap text-xs text-slate-500">{md(item.started_at)}</span>
                  {hm(item.started_at)}
                  <span className="block font-mono text-[11px] text-slate-400">{item.run_id}</span>
                </td>
                <td className="px-3 py-4">
                  <span className="font-medium">{text.service}</span>
                  <span className="text-slate-500"> · {text.what}</span>
                  <span className="ml-2 tabular-nums text-slate-400">{text.value}</span>
                </td>
                {showTrigger && (
                  <td className="px-3 py-4 text-slate-500">
                    {item.trigger === "watcher" ? "자동 감지" : item.trigger === "manual" ? "직접 시작" : "—"}
                  </td>
                )}
                <td className="px-3 py-4">
                  <StatusLabel item={item} />
                </td>
                <td className="px-3 py-4 text-right">
                  {current && <span className="mr-3 text-xs text-slate-400">지금 보는 조사</span>}
                  <button
                    onClick={() => open(item)}
                    disabled={example}
                    title={example ? "예시라서 열 수 없어요" : undefined}
                    className={`rounded-md px-3 py-1.5 text-[13px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                      urgent
                        ? "bg-red-600 text-white hover:bg-red-700"
                        : "border border-slate-300 text-slate-700 hover:border-slate-500"
                    }`}
                  >
                    {urgent ? "승인하러 가기" : "열기"}
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
