"use client";

import { useEffect, useState } from "react";
import { Check, Loader2 } from "lucide-react";
import { useTypewriter } from "../investigate/typewriter";
import { Btn, Card, ExampleBadge, PageHead } from "@/components/ui";
import { NoRun, Waiting } from "@/components/RunState";
import { RunbookResult } from "@/components/RunbookPanel";
import { FOUND_BY_LABEL, collectRecords, hm, md } from "@/lib/agent";
import { useRun } from "@/lib/run";

const OUTCOME = {
  recovered: "복구됨",
  manual: "수동 대응 (복구안 두 번 반려)",
  uncertain: "원인 불확실 · 사람에게 넘김",
  failed: "조사 중 오류",
} as const;

function Sec({ title, at, s, children }: { title: string; at: number; s: number; children: React.ReactNode }) {
  if (s < at) return null;
  return (
    <div className="animate-fade-up mt-6">
      <h3 className="text-xs font-bold text-slate-600">{title}</h3>
      <div className="mt-2 text-sm leading-7">{children}</div>
    </div>
  );
}

export default function ReportPage() {
  const { runId, events, last } = useRun();
  const ready = last("report_ready");
  const report = ready?.report;
  const finished = last("finished");
  const [prevention, setPrevention] = useState("");
  const [showJson, setShowJson] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  // 에이전트가 초안을 쓰는 연출: 1~6 단계로 섹션이 하나씩 나타남
  const [s, setS] = useState(0);
  useEffect(() => {
    if (!report || s >= 6) return;
    const id = setTimeout(() => setS((x) => x + 1), s === 0 ? 400 : s === 1 ? 2600 : 900);
    return () => clearTimeout(id);
  }, [report, s]);
  const summary = report?.summary ?? "";
  const typed = useTypewriter(summary, s >= 1, 18);

  if (!runId) return <NoRun />;
  if (!report) {
    if (finished?.outcome === "failed")
      return <Waiting text={`조사가 오류로 끝났어요. ${finished.message}`} back={{ href: "/", label: "다시 시작하기" }} />;
    return <Waiting text="조사가 끝나면 에이전트가 보고서 초안을 써요…" />;
  }

  const writing = s < 6;
  const records = collectRecords(events);
  const approvedBy = last("approval_decided");

  const saved: [string, string][] = [
    ["증상", report.title],
    ["원인", report.cause ?? "원인 불확실"],
    ["아니었던 원인", report.ruled_out.map((x) => x.cause).join(", ") || "없음"],
    ["고친 방법", report.action],
    ["결과", report.result],
    ["재발 방지", "위에서 작성한 내용"],
  ];

  return (
    <div>
      <PageHead
        eyebrowExtra={
          writing ? (
            <span className="inline-flex items-center gap-1.5 text-xs text-slate-500">
              <Loader2 size={13} className="animate-spin" /> 에이전트가 초안을 쓰는 중 · {Math.min(s, 6)}/6
            </span>
          ) : (
            <span className="inline-flex animate-fade-up items-center gap-1 text-xs font-medium text-emerald-700">
              <Check size={13} strokeWidth={3} /> 초안 완성
              {finished && <span className="ml-2 text-slate-500">· 결과: {OUTCOME[finished.outcome]}</span>}
            </span>
          )
        }
        eyebrow="보고서 초안"
        sub="에이전트가 초안을 쓰고, 사람이 고친 뒤 확정한다"
      />
      <div className="grid items-start gap-6 lg:grid-cols-[1fr_310px]">
        <div className="space-y-6">
          <Card>
            <h2 className="text-lg font-bold">{report.title} 사후 보고</h2>
            <Sec title="요약" at={1} s={s}>
              {summary.slice(0, typed)}
              {typed < summary.length && <span className="animate-pulse text-slate-400">▍</span>}
            </Sec>
            <Sec title="타임라인" at={2} s={s}>
              <ul>
                {report.timeline.map((t) => (
                  <li key={`${t.at}-${t.text}`}>
                    <span className="mr-2 tabular-nums text-slate-500">{md(t.at)} {hm(t.at)}</span>
                    <span className={t.role === "cause" ? "font-semibold text-red-600" : t.role === "unrelated" ? "text-slate-400" : ""}>
                      {t.text}
                    </span>
                  </li>
                ))}
              </ul>
            </Sec>
            <Sec title="원인과 근거" at={3} s={s}>
              <p>{report.cause ?? "원인 불확실: 기록이 부족해 원인을 정하지 않았다"}</p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {report.evidence_ids.map((i) => (
                  <span key={i} className="rounded-full border border-slate-400 px-3 py-1 font-mono text-xs">
                    {i}
                  </span>
                ))}
                {report.evidence_ids.length > 0 && (
                  <button
                    onClick={() => setShowJson((v) => !v)}
                    className="rounded-md border border-slate-900 bg-white px-3 py-1.5 text-sm font-bold"
                  >
                    {showJson ? "근거 JSON 접기" : "근거 JSON 보기"}
                  </button>
                )}
              </div>
              {showJson && (
                <pre className="mt-3 overflow-x-auto rounded-md bg-slate-900 p-4 font-mono text-xs leading-6 text-slate-100">
                  {JSON.stringify(
                    report.evidence_ids.map((id) => records.get(id) ?? { id }),
                    null,
                    2,
                  )}
                </pre>
              )}
            </Sec>
            <Sec title="배제한 원인과 이유" at={4} s={s}>
              {report.ruled_out.length === 0 && <p className="text-slate-400">없음</p>}
              {report.ruled_out.map((x) => (
                <p key={x.cause}>
                  {x.cause} ({FOUND_BY_LABEL[x.found_by]}): {x.reason}
                </p>
              ))}
            </Sec>
            <Sec title="조치" at={5} s={s}>
              <p>{report.action}</p>
              <p className="text-slate-600">
                결과: {report.result} {(ready?.example || last("recovery_checked")?.example) && <ExampleBadge />}
              </p>
              {approvedBy && (
                <p className="text-slate-600">
                  승인 기록: {approvedBy.round}차 {approvedBy.decision === "approved" ? "승인" : "반려"} · {hm(approvedBy.at)}
                </p>
              )}
            </Sec>
            <Sec title="재발 방지 (사람이 작성)" at={6} s={s}>
              <textarea
                value={prevention}
                onChange={(e) => setPrevention(e.target.value)}
                placeholder="예: payment 실패율 경고 규칙 추가"
                className="h-24 w-full resize-none rounded-md border border-slate-400 p-3 text-sm"
              />
            </Sec>
          </Card>

          {!writing && (
            <div className="animate-fade-up">
              <Card title="과거 장애 기록에 저장할 내용">
                <dl className="grid grid-cols-[110px_1fr] gap-y-3 text-sm">
                  {saved.map(([k, v]) => (
                    <div key={k} className="contents">
                      <dt className="text-slate-600">{k}</dt>
                      <dd>{k === "재발 방지" && prevention ? prevention : v}</dd>
                    </div>
                  ))}
                </dl>
                <p className="mt-4 border-t border-slate-200 pt-4 text-sm text-slate-600">
                  원인과 고친 방법은 조사가 끝나면 RunBook 에 자동으로 저장된다 (오른쪽 RunBook 칸). 다음에 비슷한 장애가 나면 에이전트가 찾아 쓴다.
                </p>
              </Card>
            </div>
          )}
        </div>

        <div className="space-y-4 lg:sticky lg:top-6">
          <Card title="확정하기">
            <Btn className="w-full py-3" disabled={confirmed || writing} onClick={() => setConfirmed(true)}>
              {confirmed ? "확정됨 · 처리 완료" : writing ? "초안 작성 중…" : "확정하기"}
            </Btn>
            {confirmed && (
              <p className="animate-fade-up mt-3 flex items-center gap-1.5 text-sm font-medium text-emerald-700">
                <Check size={15} strokeWidth={3} /> 확정했어요. (서버 저장은 아직 연결 전)
              </p>
            )}
            <p className="mt-3 text-xs leading-5 text-slate-600">
              확정 버튼은 아직 서버에 저장하지 않는다. RunBook 저장은 확정과 상관없이 자동으로 된다
            </p>
            <Btn variant="outline" className="mt-4 w-full py-3">
              수정 요청
            </Btn>
            <Btn variant="outline" className="mt-3 w-full py-3">
              메신저로 공유
            </Btn>
          </Card>
          <Card title="RunBook">
            <RunbookResult />
          </Card>
          <Card title="에이전트가 쓴 근거">
            <ul className="space-y-3 text-sm">
              <li>도구 호출 {report.tool_calls}회</li>
              <li>재조사 {report.retries}회</li>
              <li>
                <a href="/investigate" className="text-slate-900 underline underline-offset-2">
                  조사 기록 다시 보기
                </a>
              </li>
              <li>
                <a href={report.cause ? "/analysis" : "/analysis/uncertain"} className="text-slate-900 underline underline-offset-2">
                  원인 분석 다시 보기
                </a>
              </li>
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}
