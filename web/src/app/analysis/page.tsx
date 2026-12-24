"use client";

import { useEffect, useState } from "react";
import { Check, Loader2, X } from "lucide-react";
import { Btn, Card, ExampleBadge, LinkBtn, PageHead } from "@/components/ui";
import { EvidenceItem } from "@/components/Evidence";
import { serviceText } from "@/lib/alertText";
import { easyWords } from "@/lib/plainText";
import { NoRun, Waiting } from "@/components/RunState";
import { CONFIDENCE_LABEL, FOUND_BY_LABEL, collectRecords, exampleRecordIds, exampleRounds, hm } from "@/lib/agent";
import { useRun } from "@/lib/run";

const ROLE = {
  cause: "진짜 원인",
  symptom: "증상",
  unrelated: "관련 없음",
  action: "조치",
} as const;

/** 화면이 열리면 한 단계씩 나타나는 연출. total 까지 센다 */
function useReveal(total: number) {
  const [s, setS] = useState(0);
  useEffect(() => {
    if (s >= total) return;
    const id = setTimeout(() => setS((x) => x + 1), s === 0 ? 400 : 650);
    return () => clearTimeout(id);
  }, [s, total]);
  return s;
}

export default function AnalysisPage() {
  const { runId, events, last } = useRun();
  const analysis = last("analysis_done");
  const uncertain = last("cause_uncertain");
  const d = analysis?.diagnosis;
  // 연출 순서: 타임라인 항목들 → 인과 사슬 → 결론 검토 항목들 → 판정
  const tl = d?.timeline.length ?? 0;
  const checks = d?.checks.length ?? 0;
  const s = useReveal(tl + 1 + checks + 1);

  if (!runId) return <NoRun />;
  if (!analysis || !d) {
    if (uncertain)
      return (
        <Waiting
          text="이번 조사는 원인을 정하지 못했어요."
          back={{ href: "/analysis/uncertain", label: "원인 불확실 화면 보기" }}
        />
      );
    return <Waiting text="지휘관이 담당 보고를 모아 원인을 판단하는 중이에요…" back={{ href: "/investigate", label: "조사 화면 보기" }} />;
  }

  const records = collectRecords(events);
  const examples = exampleRecordIds(events);
  const fakeRounds = exampleRounds(events);
  const chainAt = tl + 1;
  const verdictAt = tl + 1 + checks + 1;
  const allPassed = d.checks.every((c) => c.passed);

  return (
    <div>
      <PageHead
        eyebrow="원인 분석"
        eyebrowExtra={
          <span className="rounded-full bg-slate-900 px-4 py-1.5 text-sm font-bold text-white">
            ✓ 원인 찾음 · 확신 {CONFIDENCE_LABEL[d.confidence]}
          </span>
        }
        sub="담당과 추가 확인의 결과를 시간순으로 엮어 원인을 고르고, 그럴듯하지만 틀린 원인을 근거와 함께 뺀다"
      />

      <Card title="타임라인">
        <div className="relative grid gap-4 pt-1" style={{ gridTemplateColumns: `repeat(${Math.max(tl, 1)}, minmax(0, 1fr))` }}>
          <div className="absolute left-3 right-3 top-[13px] h-px bg-slate-200" />
          <div
            className="absolute left-3 top-[13px] h-px bg-slate-900 transition-[width] duration-700"
            style={{ width: `calc((100% - 24px) * ${tl > 1 ? Math.min(Math.max(s - 1, 0), tl - 1) / (tl - 1) : 1})` }}
          />
          {d.timeline.map((e, i) => {
            const reached = s >= i + 1;
            const real = e.role === "cause";
            const out = e.role === "unrelated" && s >= chainAt;
            return (
              <div
                key={`${e.at}-${e.text}`}
                className={`relative transition-opacity duration-500 ${reached ? "opacity-100" : "opacity-30"}`}
              >
                <span
                  className={`relative z-10 block h-6 w-6 rounded-full border-2 transition-colors duration-500 ${
                    real && reached
                      ? "border-red-600 bg-red-600"
                      : reached
                        ? "border-slate-900 bg-white"
                        : "border-slate-300 bg-white"
                  }`}
                />
                {real && s === i + 1 && (
                  <span className="absolute left-0 top-0 h-6 w-6 animate-ping rounded-full bg-red-400/60" />
                )}
                <p className={`mt-4 text-sm font-semibold ${out ? "text-slate-400 line-through" : ""}`}>
                  {hm(e.at)} {easyWords(e.text)}
                </p>
                <p className="mt-1 text-sm text-slate-500">
                  {ROLE[e.role]}
                  {out && (
                    <span className="animate-fade-up ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-500">
                      배제
                    </span>
                  )}
                </p>
                {e.evidence_id && <p className="mt-1 break-all font-mono text-[10.5px] text-slate-400">{e.evidence_id}</p>}
              </div>
            );
          })}
        </div>
        <div className="mt-6 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4 text-sm">
          <span className="mr-1 text-[13px] font-semibold text-slate-500">인과 사슬</span>
          {d.chain.map((c, i) => (
            <span key={c} className="flex items-center gap-2">
              {i > 0 && (
                <span className={`transition-opacity duration-500 ${s >= chainAt ? "opacity-100" : "opacity-0"}`}>→</span>
              )}
              <span
                className={`rounded border px-2 py-1 font-medium transition-all duration-500 ${
                  s >= chainAt
                    ? i === d.chain.length - 1
                      ? "border-red-600 text-red-600 opacity-100"
                      : "border-slate-900 opacity-100"
                    : "border-slate-200 opacity-0"
                }`}
                style={{ transitionDelay: `${i * 150}ms` }}
              >
                {easyWords(c)}
              </span>
            </span>
          ))}
        </div>
      </Card>

      <div className="mt-6 grid items-start gap-6 lg:grid-cols-2">
        <section className="rounded-lg border border-slate-900 bg-white p-6">
          <h2 className="text-xs font-bold">판단한 원인 {analysis.example && <ExampleBadge className="ml-1" />}</h2>
          <p className="mt-5 text-xl font-bold leading-8">{easyWords(d.cause)}</p>
          <p className="mt-2 text-sm text-slate-500">
            원인 프로그램 <b className="text-slate-900">{serviceText(d.target)}</b> · 근거 {d.evidence_ids.length}개
          </p>
          <div className="mt-5 space-y-3">
            {d.evidence_ids.map((id) => {
              const r = records.get(id);
              return <EvidenceItem key={id} id={id} record={r} tag={r?.source} example={examples.has(id)} />;
            })}
          </div>
        </section>

        <Card title="배제한 원인과 이유">
          {d.ruled_out.length === 0 ? (
            <p className="text-sm text-slate-400">배제한 원인이 없어요</p>
          ) : (
            <div className="space-y-4">
              {d.ruled_out.map((x) => (
                <div key={x.cause} className="rounded-md border border-slate-200 p-4">
                  <div className="flex items-start justify-between gap-3">
                    <h3 className="font-bold line-through">{easyWords(x.cause)}</h3>
                    <span className="shrink-0 rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-xs text-slate-600">
                      {FOUND_BY_LABEL[x.found_by]}
                    </span>
                  </div>
                  <p className="mt-2 text-sm leading-6 text-slate-700">{easyWords(x.reason)}</p>
                  <div className="mt-3 space-y-2">
                    {x.evidence_ids.map((id) => (
                      <EvidenceItem key={id} id={id} record={records.get(id)} example={examples.has(id)} />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>

      <Card title="결론 검토" className="mt-6">
        <div className="flex flex-wrap items-end justify-between gap-6">
          <div className="min-w-0 flex-1 text-sm">
            <div className="flex flex-wrap gap-2">
              {d.checks.map((c, i) => {
                const done = s >= chainAt + 1 + i;
                const active = s === chainAt + i;
                return (
                  <span
                    key={c.name}
                    className={`inline-flex items-center gap-1.5 rounded border px-2.5 py-1 text-xs transition-colors duration-300 ${
                      done ? (c.passed ? "border-slate-900 text-slate-900" : "border-red-600 text-red-600") : "border-slate-200 text-slate-400"
                    }`}
                  >
                    {done ? (
                      c.passed ? (
                        <Check size={12} strokeWidth={3} className="text-emerald-600" />
                      ) : (
                        <X size={12} strokeWidth={3} />
                      )
                    ) : active ? (
                      <Loader2 size={12} className="animate-spin" />
                    ) : (
                      <span className="h-1.5 w-1.5 rounded-full bg-slate-300" />
                    )}
                    {c.name}
                  </span>
                );
              })}
            </div>
            <p className="mt-4 min-h-6">
              {s >= verdictAt ? (
                <span className="animate-fade-up">
                  판정 결과: <b>{allPassed ? "근거 충분" : "일부 검토 통과 못 함"} · 재조사 {analysis.retries.length} / 2회</b>
                </span>
              ) : (
                <span className="text-slate-400">근거를 하나씩 검증하는 중…</span>
              )}
            </p>
            {analysis.retries.length > 0 && (
              <ul className="mt-3 space-y-1 text-slate-600">
                {analysis.retries.map((r) => (
                  <li key={r.round}>
                    재조사 {r.round}회 · {FOUND_BY_LABEL[r.agent]}: “{easyWords(r.question)}” → {easyWords(r.answer)} {fakeRounds.has(r.round) && <ExampleBadge />}
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-2 leading-6 text-slate-500">
              근거가 부족하면 지휘관이 질문을 만들어 담당에게 다시 조사시킨다 (최대 2회). 2회 해도 부족하면 원인을
              지어내지 않고 사람에게 넘긴다.
            </p>
          </div>
          {s >= verdictAt ? (
            <LinkBtn href="/approval" className="animate-fade-up px-8 py-4">
              복구안 보기 →
            </LinkBtn>
          ) : (
            <Btn disabled className="px-8 py-4">
              검토 중…
            </Btn>
          )}
        </div>
      </Card>
    </div>
  );
}
