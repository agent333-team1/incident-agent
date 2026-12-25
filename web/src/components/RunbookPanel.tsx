"use client";

// RunBook 표시 (이슈 #49 부탁 2).
// RunBook = 지난 조사에서 뽑아 둔 "이런 증상이면 원인은 이것, 이렇게 고쳤다" 메모장.
// 1) 참고한 RunBook: 에이전트가 이번 조사에서 RunBook 을 찾아봤으면 그 카드를 보여 준다.
// 2) RunBook 에 저장됨: 조사가 끝나면 보고서 서버가 5~10초 뒤에 이번 조사를 RunBook 에 저장한다.
// 3) 점수: 정답지가 있는 장애면 보고서 서버가 채점한 결과를 보여 준다.

import { useEffect, useState } from "react";
import { collectRecords, type AgentRecord } from "@/lib/agent";
import { toLocalTimes } from "@/lib/localTime";
import { easyWords } from "@/lib/plainText";
import { findReportRun, savedRunbookCard, type GradeItem, type RunbookCard, type Verdict } from "@/lib/reports";
import { useRun } from "@/lib/run";

const GRADE_LABEL: Record<string, string> = {
  root_cause: "원인을 맞혔나",
  trap: "헷갈리는 원인에 안 속았나",
  evidence: "근거가 진짜 조회 결과인가",
  approval_order: "승인 순서를 지켰나",
  real_recovery: "실제로 복구됐나",
  uncertain: "모를 땐 모른다고 했나",
  approval_time: "승인까지 걸린 시간",
  runbook: "RunBook 을 참고했나",
};

const VERDICT: Record<Verdict, { text: string; cls: string }> = {
  pass: { text: "통과", cls: "bg-emerald-50 text-emerald-700" },
  fail: { text: "실패", cls: "bg-red-50 text-red-700" },
  "n/a": { text: "해당 없음", cls: "bg-slate-100 text-slate-500" },
  unverifiable: { text: "확인 불가", cls: "bg-slate-100 text-slate-500" },
};

const POLL_MS = 5000;
const POLL_TRIES = 24; // 끝나고 2분까지 기다린다

/** 에이전트가 이번 조사에서 찾아본 RunBook 카드 (같은 카드는 한 번만) */
export function usedRunbooks(records: Map<string, AgentRecord>) {
  const seen = new Map<string, AgentRecord>();
  for (const r of records.values()) {
    if (r.source !== "runbook") continue;
    const key = typeof r.raw.id === "string" ? r.raw.id : r.id;
    if (!seen.has(key)) seen.set(key, r);
  }
  return [...seen.values()];
}

/** RunBook 메모의 글은 서버가 쓴 그대로라 시각이 UTC 다. 화면의 다른 시각과 맞게 바꾸고 쉬운 말로 */
function plain(text: string, base: string) {
  return easyWords(toLocalTimes(text, base));
}

function cardBase(r: AgentRecord) {
  return typeof r.raw.created_at === "string" ? r.raw.created_at : r.at;
}

function cardCause(r: AgentRecord) {
  return plain(typeof r.raw.cause === "string" && r.raw.cause ? r.raw.cause : r.summary, cardBase(r));
}

/** 참고한 RunBook — 승인 대기 중에 복구안 옆에 보여 준다 */
export function UsedRunbook() {
  const { events } = useRun();
  const used = usedRunbooks(collectRecords(events));
  return (
    <div className="mt-6 rounded-md border border-slate-200 bg-slate-50 p-4 text-sm leading-6">
      <p className="font-bold">참고한 RunBook</p>
      {used.length === 0 ? (
        <p className="text-slate-600">없음 · 지난 조사 메모 중 비슷한 증상을 찾지 못했어요.</p>
      ) : (
        <ul className="mt-1 space-y-2">
          {used.map((r) => (
            <li key={r.id}>
              <p className="text-slate-800">{cardCause(r)}</p>
              {typeof r.raw.resolution === "string" && r.raw.resolution && (
                <p className="text-slate-600">그때 고친 방법: {plain(r.raw.resolution, cardBase(r))}</p>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

type Result = {
  key: string; // 어느 조사의 결과인지 (조사를 바꾸면 이전 결과를 안 보여 준다)
  card: RunbookCard | null;
  gaveUp: boolean;
  grade: Record<string, GradeItem> | null;
};

/** RunBook 에 저장됨 + 점수 — 조사가 끝난 뒤 보고서 서버에 물어본다 */
export function RunbookResult() {
  const { runId, events, last } = useRun();
  const finished = last("finished");
  const firstAt = events[0]?.at;
  const key = `${runId}|${firstAt}`;
  const [result, setResult] = useState<Result | null>(null);

  useEffect(() => {
    if (!runId || !finished || !firstAt) return;
    let stop = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let tries = 0;
    let grade: Record<string, GradeItem> | null = null;
    const update = (card: RunbookCard | null, gaveUp: boolean) => {
      if (!stop) setResult({ key, card, gaveUp, grade });
    };

    const check = async () => {
      tries += 1;
      try {
        const run = await findReportRun(runId, firstAt);
        if (stop) return;
        grade = run?.grade ?? grade;
        const card = run ? await savedRunbookCard(run.started_at, runId) : null;
        if (stop) return;
        if (card) {
          update(card, false);
          // 점수는 저장과 같이 생기거나 조금 늦게 생긴다. 한 번 더 물어본다.
          if (!grade)
            timer = setTimeout(async () => {
              const again = await findReportRun(runId, firstAt).catch(() => null);
              grade = again?.grade ?? null;
              update(card, false);
            }, POLL_MS);
          return;
        }
      } catch {
        // 보고서 서버가 잠깐 안 되면 다음 차례에 다시 물어본다
      }
      if (stop) return;
      if (tries >= POLL_TRIES) update(null, true);
      else timer = setTimeout(check, POLL_MS);
    };
    check();
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [runId, finished, firstAt, key]);

  const mine = result?.key === key ? result : null;
  const save = !finished
    ? { kind: "waiting" as const }
    : mine?.card
      ? { kind: "saved" as const, card: mine.card }
      : mine?.gaveUp
        ? { kind: "not_saved" as const }
        : { kind: "checking" as const };
  const grade = mine?.grade ?? null;
  const items = grade ? Object.entries(grade) : [];

  return (
    <div className="text-sm leading-6">
      <p className="font-bold">RunBook 저장</p>
      {save.kind === "waiting" && <p className="text-slate-600">조사가 끝나면 이번 조사를 RunBook 에 저장해요.</p>}
      {save.kind === "checking" && <p className="text-slate-600">RunBook 에 저장되는 중이에요… (보통 10초 안)</p>}
      {save.kind === "not_saved" && <p className="text-slate-600">RunBook 에 저장되지 않았어요.</p>}
      {save.kind === "saved" && (
        <div>
          <p className="font-medium text-emerald-700">RunBook 에 저장됨</p>
          {save.card.source !== runId && (
            <p className="text-slate-600">
              비슷한 증상의 메모가 이미 있어서 새로 만들지 않고 그 메모에 합쳤어요. (이 증상 {save.card.hits}번째)
            </p>
          )}
          <p className="mt-1 text-slate-700">{plain(save.card.cause, save.card.created_at)}</p>
          <p className="text-xs text-slate-500">다음에 비슷한 장애가 나면 에이전트가 이 메모를 찾아 참고해요.</p>
        </div>
      )}

      {save.kind === "saved" && items.length === 0 && (
        <p className="mt-3 text-xs text-slate-500">점수: 정답지가 없는 장애라 채점하지 않았어요.</p>
      )}
      {items.length > 0 && (
        <>
          <p className="mt-5 font-bold">점수 (정답지와 비교)</p>
          <ul className="mt-2 space-y-1.5">
            {items.map(([key, item]) => {
              const v = VERDICT[item.verdict] ?? VERDICT.unverifiable;
              return (
                <li key={key} title={item.detail} className={`flex items-center justify-between gap-3 ${key === "runbook" ? "font-bold" : ""}`}>
                  <span>{GRADE_LABEL[key] ?? key}</span>
                  <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${v.cls}`}>{v.text}</span>
                </li>
              );
            })}
          </ul>
          <p className="mt-2 text-xs text-slate-500">항목에 마우스를 올리면 채점 이유가 보여요.</p>
        </>
      )}
    </div>
  );
}
