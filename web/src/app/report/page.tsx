"use client";

import { useEffect, useState } from "react";
import { Check, Loader2 } from "lucide-react";
import { useTypewriter } from "../investigate/typewriter";
import { Btn, Card, PageHead } from "@/components/ui";

const IDS = ["metric-db1-0210", "dblog-db1-0210-01", "apperr-order-0213-17"];

const SAVED: [string, string][] = [
  ["증상", "주문 API 5xx 급증, DB 쓰기 실패"],
  ["원인", "db-1 디스크 가득 참"],
  ["아니었던 원인", "배포 v2.4.1, 결제 API 지연, 트래픽 급증, 설정 변경"],
  ["고친 방법", "[승인된 복구안]"],
  ["결과", "02:28 정상 확인"],
  ["재발 방지", "위에서 작성한 내용"],
];

function Sec({
  title,
  at,
  s,
  children,
}: {
  title: string;
  at: number;
  s: number;
  children: React.ReactNode;
}) {
  if (s < at) return null;
  return (
    <div className="animate-fade-up mt-6">
      <h3 className="text-xs font-bold text-slate-600">{title}</h3>
      <div className="mt-2 text-sm leading-7">{children}</div>
    </div>
  );
}

export default function ReportPage() {
  const [prevention, setPrevention] = useState("");
  const [showJson, setShowJson] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  // 에이전트가 초안을 쓰는 연출: 1~6 단계로 섹션이 하나씩 나타남
  const [s, setS] = useState(0);
  useEffect(() => {
    if (s >= 6) return;
    const id = setTimeout(() => setS((x) => x + 1), s === 0 ? 400 : s === 1 ? 2600 : 900);
    return () => clearTimeout(id);
  }, [s]);
  const summary =
    "02:10 db-1 디스크가 가득 차 쓰기가 실패했고, 02:13부터 주문 API가 500을 냈다. [승인된 복구안]으로 02:28 복구했다. (예: 오래된 로그 정리)";
  const typed = useTypewriter(summary, s >= 1, 18);
  const writing = s < 6;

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
            </span>
          )
        }
        eyebrow="보고서 초안"
        sub="에이전트가 초안을 쓰고, 사람이 고친 뒤 확정한다"
      />
      <div className="grid items-start gap-6 lg:grid-cols-[1fr_310px]">
        <div className="space-y-6">
          <Card>
            <h2 className="text-lg font-bold">[P1] 주문 API 5xx 급증 사후 보고</h2>
            <Sec title="요약" at={1} s={s}>
              {summary.slice(0, typed)}
              {typed < summary.length && (
                <span className="animate-pulse text-slate-400">▍</span>
              )}
            </Sec>
            <Sec title="타임라인" at={2} s={s}>
              02:08 배포 v2.4.1 · 02:10 디스크 99.8% · 02:13 알림 · 02:22 승인 · 02:28 정상 확인
            </Sec>
            <Sec title="원인과 근거" at={3} s={s}>
              <p>디스크 99.8%, DB “공간 부족” 오류, API 에러 대부분이 쓰기 실패</p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {IDS.map((i) => (
                  <span
                    key={i}
                    className="rounded-full border border-slate-400 px-3 py-1 font-mono text-xs"
                  >
                    {i}
                  </span>
                ))}
                <button
                  onClick={() => setShowJson((v) => !v)}
                  className="rounded-md border border-slate-900 bg-white px-3 py-1.5 text-sm font-bold"
                >
                  {showJson ? "근거 JSON 접기" : "근거 JSON 보기"}
                </button>
              </div>
              {showJson && (
                <pre className="mt-3 overflow-x-auto rounded-md bg-slate-900 p-4 font-mono text-xs leading-6 text-slate-100">
                  {JSON.stringify({ evidence: IDS }, null, 2)}
                </pre>
              )}
            </Sec>
            <Sec title="배제한 원인과 이유" at={4} s={s}>
              <p>02:08 배포: 에러가 코드가 아닌 DB 쓰기에서 발생</p>
              <p>결제 API 지연: 응답 시간이 평소 범위</p>
              <p>트래픽 급증 (추가 확인): 요청량이 평소 범위</p>
              <p>설정 변경 (추가 확인): 변경 기록 없음</p>
            </Sec>
            <Sec title="조치" at={5} s={s}>
              <p>[승인된 복구안] · 예: 오래된 로그 정리 (승인자: [승인자])</p>
              <p className="text-slate-600">대안으로 승인됐다면 1차 반려 사유도 함께 기록</p>
            </Sec>
            <Sec title="재발 방지 (사람이 작성)" at={6} s={s}>
              <textarea
                value={prevention}
                onChange={(e) => setPrevention(e.target.value)}
                placeholder="예: 디스크 80% 경고 규칙 추가, 로그 보관 기간 정리"
                className="h-24 w-full resize-none rounded-md border border-slate-400 p-3 text-sm"
              />
            </Sec>
          </Card>

          {!writing && (
          <div className="animate-fade-up">
          <Card title="과거 장애 기록에 저장할 내용">
            <dl className="grid grid-cols-[110px_1fr] gap-y-3 text-sm">
              {SAVED.map(([k, v]) => (
                <div key={k} className="contents">
                  <dt className="text-slate-600">{k}</dt>
                  <dd>{k === "재발 방지" && prevention ? prevention : v}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-4 border-t border-slate-200 pt-4 text-sm text-slate-600">
              벡터 DB에 저장되어 다음에 비슷한 장애가 나면 ② 조사에서 자동으로 찾아 쓴다.
            </p>
          </Card>
          </div>
          )}
        </div>

        <div className="space-y-4 lg:sticky lg:top-6">
          <Card title="확정하기">
            <Btn
              className="w-full py-3"
              disabled={confirmed || writing}
              onClick={() => setConfirmed(true)}
            >
              {confirmed ? "확정됨 · 처리 완료" : writing ? "초안 작성 중…" : "확정하고 저장"}
            </Btn>
            {confirmed && (
              <p className="animate-fade-up mt-3 flex items-center gap-1.5 text-sm font-medium text-emerald-700">
                <Check size={15} strokeWidth={3} /> 과거 장애 기록에 저장했어요.{" "}
                <a href="/history" className="underline underline-offset-2">
                  보러 가기
                </a>
              </p>
            )}
            <p className="mt-3 text-xs leading-5 text-slate-600">
              저장하면 이 장애는 ‘처리 완료’로 바뀌고, 과거 장애 기록에도 추가된다
            </p>
            <Btn variant="outline" className="mt-4 w-full py-3">
              수정 요청
            </Btn>
            <Btn variant="outline" className="mt-3 w-full py-3">
              메신저로 공유
            </Btn>
          </Card>
          <Card title="에이전트가 쓴 근거">
            <ul className="space-y-3 text-sm">
              <li>도구 호출 8회 (추가 확인 2회 포함)</li>
              <li>재조사 0회</li>
              <li>참고한 과거 장애 2건</li>
              <li>
                <a href="/investigate" className="text-slate-900 underline underline-offset-2">
                  조사 기록 다시 보기
                </a>
              </li>
              <li>
                <a href="/analysis" className="text-slate-900 underline underline-offset-2">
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
