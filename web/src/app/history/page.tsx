"use client";

import { useState } from "react";
import { Card } from "@/components/ui";

type Rec = {
  id: number;
  sev: string;
  title: string;
  cause: string;
  fix: string;
  symptom: string;
  not: string;
  result: string;
  prevent: string;
  excluded?: boolean;
};

const INITIAL: Rec[] = [
  { id: 1, sev: "P1", title: "주문 DB 디스크 가득 참", cause: "db-1 디스크 가득 참", fix: "오래된 로그 정리", symptom: "주문 API 5xx 급증, DB 쓰기 실패", not: "트래픽 급증", result: "정상 확인", prevent: "로그 보관 기간 정리" },
  { id: 2, sev: "P1", title: "배포 직후 결제 화면 오류", cause: "배포한 코드의 오류", fix: "배포 롤백", symptom: "배포 5분 뒤 5xx 급증", not: "DB 디스크", result: "정상 확인", prevent: "배포 전 스모크 테스트" },
  { id: 3, sev: "P2", title: "결제 응답 지연", cause: "외부 결제 API 장애", fix: "우회 경로로 전환", symptom: "결제 응답 시간 급증", not: "서버 CPU", result: "정상 확인", prevent: "타임아웃·우회 경로 점검" },
  { id: 4, sev: "P2", title: "로그인 실패 급증", cause: "인증서 만료", fix: "인증서 갱신", symptom: "로그인 요청 실패 급증", not: "배포", result: "정상 확인", prevent: "만료 알림 추가", excluded: true },
];

function Hl({ text, q }: { text: string; q: string }) {
  const k = q.trim();
  if (!k) return <>{text}</>;
  const i = text.indexOf(k);
  if (i < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, i)}
      <mark className="rounded bg-yellow-200 px-0.5">{text.slice(i, i + k.length)}</mark>
      {text.slice(i + k.length)}
    </>
  );
}

export default function HistoryPage() {
  const [recs, setRecs] = useState(INITIAL);
  const [sel, setSel] = useState(1);
  const [q, setQ] = useState("");

  const list = recs.filter((r) =>
    q.trim()
      ? [r.title, r.cause, r.symptom, r.fix].some((t) => t.includes(q.trim()))
      : true,
  );
  const cur = recs.find((r) => r.id === sel) ?? recs[0];

  return (
    <div>
      <h1 className="text-3xl font-bold">과거 장애 기록</h1>
      <p className="mt-3 text-sm text-slate-600">
        확정한 보고서가 여기에 쌓이고, 새 장애가 나면 ② 조사에서 비슷한 기록을 자동으로 찾아 쓴다
      </p>

      <Card title="증상으로 찾기" className="mt-6">
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="예: 주문이 안 되고 DB 쓰기 오류가 난다"
          className="w-full rounded-md border border-slate-400 px-4 py-2.5 text-sm"
        />
      </Card>

      <div className="mt-6 grid items-start gap-6 lg:grid-cols-[1fr_1fr]">
        <Card>
          <div className="mb-3 flex items-center justify-between">
            <h2 className="font-bold">기록 {list.length}건</h2>
            <span className="text-xs text-slate-600">최신순</span>
          </div>
          <div className="space-y-3">
            {list.map((r, idx) => (
              <button
                key={r.id}
                style={{ animationDelay: `${idx * 70}ms` }}
                onClick={() => setSel(r.id)}
                className={`animate-fade-up block w-full rounded-md p-4 text-left text-sm transition-colors ${
                  r.id === sel
                    ? "border border-slate-900"
                    : "border border-slate-300"
                } ${r.excluded ? "bg-slate-100" : "bg-white"}`}
              >
                <div className="flex items-center gap-2">
                  <span className="rounded-full border border-slate-500 px-2 py-0.5 text-xs">
                    {r.sev}
                  </span>
                  <b><Hl text={r.title} q={q} /></b>
                  <span className="ml-auto text-xs text-slate-600">[예시 날짜]</span>
                </div>
                <p className="mt-2 text-slate-700">
                  <span className="mr-3 text-slate-500">원인</span>
                  <Hl text={r.cause} q={q} />
                </p>
                <p className="text-slate-700">
                  <span className="mr-3 text-slate-500">고친 방법</span>
                  <Hl text={r.fix} q={q} />
                </p>
                {r.excluded && <p className="mt-1 text-xs font-bold">조사에서 제외됨</p>}
              </button>
            ))}
            {list.length === 0 && (
              <p className="py-6 text-center text-sm text-slate-500">
                일치하는 기록이 없습니다
              </p>
            )}
          </div>
        </Card>

        <div key={cur.id} className="animate-fade-up">
        <Card>
          <div className="flex items-start justify-between">
            <h2 className="text-xl font-bold">{cur.title}</h2>
            <a href="/report" className="text-sm text-slate-900 underline underline-offset-2">
              보고서 보기
            </a>
          </div>
          <p className="mt-1 text-sm text-slate-600">
            {cur.sev} · [예시 날짜] · 확정한 사람 [담당자]
          </p>
          {(
            [
              ["증상", cur.symptom],
              ["원인", cur.cause],
              ["아니었던 원인", cur.not],
              ["고친 방법", cur.fix],
              ["결과", cur.result],
              ["재발 방지", cur.prevent],
            ] as const
          ).map(([k, v]) => (
            <div key={k} className="mt-5">
              <p className="text-xs font-bold text-slate-600">{k}</p>
              <p className="mt-1 text-sm">{v}</p>
            </div>
          ))}
          <div className="mt-6 flex gap-3 border-t border-slate-200 pt-5">
            <button className="rounded-md border border-slate-900 bg-white px-4 py-2 text-sm font-bold">
              수정
            </button>
            <button
              onClick={() =>
                setRecs((p) =>
                  p.map((r) =>
                    r.id === cur.id ? { ...r, excluded: !r.excluded } : r,
                  ),
                )
              }
              className="rounded-md border border-slate-900 bg-white px-4 py-2 text-sm font-bold"
            >
              {cur.excluded ? "조사에 다시 포함" : "조사에서 제외"}
            </button>
          </div>
          <p className="mt-3 text-xs text-slate-600">
            제외해도 기록은 지워지지 않고, ② 조사에서만 찾아 쓰지 않는다.
          </p>
        </Card>
        </div>
      </div>
    </div>
  );
}
