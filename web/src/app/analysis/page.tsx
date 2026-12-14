"use client";

import { useEffect, useState } from "react";
import { Check, Loader2 } from "lucide-react";
import { Btn, Card, LinkBtn, PageHead, SourceTag } from "@/components/ui";

const EVIDENCE = [
  {
    label: "02:10 디스크 99.8%",
    tag: "DB",
    id: "metric-db1-0210",
    json: {
      id: "metric-db1-0210",
      source: "prometheus",
      host: "db-1",
      metric: "disk_used_pct",
      at: "02:10:00",
      value: 99.8,
    },
  },
  {
    label: '02:10부터 DB "공간 부족" 오류',
    tag: "DB",
    id: "dblog-db1-0210-01",
    json: {
      id: "dblog-db1-0210-01",
      source: "db-log",
      host: "db-1",
      at: "02:10:12",
      message: "No space left on device",
    },
  },
  {
    label: 'API 에러 대부분이 "DB 쓰기 실패"',
    tag: "App",
    id: "apperr-order-0213-17",
    json: {
      id: "apperr-order-0213-17",
      source: "app-log",
      service: "주문 API",
      at: "02:13:41",
      message: "DB write failed",
    },
  },
];

const EXCLUDED = [
  {
    title: "02:08 배포 v2.4.1",
    tag: "App",
    why: "에러가 코드가 아니라 DB 쓰기에서 난다. 디스크는 배포 전부터 차오르고 있었다 [근거 데이터는 시나리오에 맞춰 만들 것]",
    id: "deploy-order-0208",
  },
  {
    title: "결제 API 지연",
    tag: "Infra",
    why: "같은 시간대 결제 API 응답 시간이 평소 범위 안이다",
    id: "latency-pay-0143-0213",
  },
  {
    title: "트래픽 급증",
    tag: "추가 확인",
    why: "알림 전후 요청량이 평소 범위다. 요청이 늘지 않았는데 에러만 늘었다",
    id: "traffic-order-0143-0213",
  },
  {
    title: "설정 변경",
    tag: "추가 확인",
    why: "조사 범위 안에 기능 플래그·환경변수 변경 기록이 없다",
    id: "config-order-0143-0213",
  },
];

const CHECKS = [
  "원인에 근거 2개 이상",
  "시간 순서가 맞음",
  "함정 후보를 근거로 뺌",
  "근거 기록 ID가 실제로 있음",
];

function JsonBtn({ open, onClick }: { open: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="shrink-0 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-[13px] font-medium hover:border-slate-900"
    >
      {open ? "JSON 접기" : "JSON 보기"}
    </button>
  );
}

export default function AnalysisPage() {
  const [openIds, setOpenIds] = useState<Set<string>>(
    new Set(["metric-db1-0210"]),
  );
  const [copied, setCopied] = useState(false);
  // 연출용 진행 단계: 1~3 타임라인, 4 인과 사슬, 5~8 결론 검토, 9 판정
  const [s, setS] = useState(0);
  useEffect(() => {
    if (s >= 9) return;
    const id = setTimeout(() => setS((x) => x + 1), s === 0 ? 400 : 650);
    return () => clearTimeout(id);
  }, [s]);
  const toggle = (id: string) =>
    setOpenIds((p) => {
      const n = new Set(p);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  return (
    <div>
      <PageHead
        eyebrow="원인 분석"
        eyebrowExtra={
          <span className="rounded-full bg-slate-900 px-4 py-1.5 text-sm font-bold text-white">
            ✓ 원인 찾음
          </span>
        }
        sub="세 담당과 추가 확인의 결과를 시간순으로 엮어 원인을 고르고, 그럴듯하지만 틀린 원인을 근거와 함께 뺀다"
      />

      <Card title="타임라인">
        <div className="relative grid grid-cols-3 gap-4 pt-1">
          <div className="absolute left-3 right-3 top-[13px] h-px bg-slate-200" />
          <div
            className="absolute left-3 top-[13px] h-px bg-slate-900 transition-[width] duration-700"
            style={{ width: `calc((100% - 24px) * ${Math.min(Math.max(s - 1, 0), 2) / 2})` }}
          />
          {[
            { t: "02:08 배포 v2.4.1", sub: "App 담당 · 함정", real: false },
            { t: "02:10 db-1 디스크 99.8%", sub: "DB 담당 · 진짜 원인", real: true },
            { t: "02:13 5xx 급증 알림", sub: "모니터링", real: false },
          ].map((e, i) => {
            const reached = s >= i + 1;
            const out = !e.real && i === 0 && s >= 5;
            return (
              <div
                key={e.t}
                className={`relative transition-opacity duration-500 ${reached ? "opacity-100" : "opacity-30"}`}
              >
                <span
                  className={`relative z-10 block h-6 w-6 rounded-full border-2 transition-colors duration-500 ${
                    e.real && reached
                      ? "border-red-600 bg-red-600"
                      : reached
                        ? "border-slate-900 bg-white"
                        : "border-slate-300 bg-white"
                  }`}
                />
                {e.real && s === 2 && (
                  <span className="absolute left-0 top-0 h-6 w-6 animate-ping rounded-full bg-red-400/60" />
                )}
                <p className={`mt-4 text-sm font-semibold ${out ? "text-slate-400 line-through" : ""}`}>
                  {e.t}
                </p>
                <p className="mt-1 text-sm text-slate-500">
                  {e.sub}
                  {out && (
                    <span className="animate-fade-up ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-500">
                      배제
                    </span>
                  )}
                </p>
              </div>
            );
          })}
        </div>
        <div className="mt-6 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4 text-sm">
          <span className="mr-1 text-[13px] font-semibold text-slate-500">인과 사슬</span>
          {["디스크 99.8%", "쓰기 실패", "주문 API 500"].map((c, i) => (
            <span key={c} className="flex items-center gap-2">
              {i > 0 && (
                <span className={`transition-opacity duration-500 ${s >= 4 ? "opacity-100" : "opacity-0"}`}>
                  →
                </span>
              )}
              <span
                className={`rounded border px-2 py-1 font-medium transition-all duration-500 ${
                  s >= 4
                    ? i === 2
                      ? "border-red-600 text-red-600 opacity-100"
                      : "border-slate-900 opacity-100"
                    : "border-slate-200 opacity-0"
                }`}
                style={{ transitionDelay: `${i * 150}ms` }}
              >
                {c}
              </span>
            </span>
          ))}
        </div>
      </Card>

      <div className="mt-6 grid items-start gap-6 lg:grid-cols-2">
        <section className="rounded-lg border border-slate-900 bg-white p-6">
          <h2 className="text-xs font-bold">판단한 원인</h2>
          <p className="mt-5 text-xl font-bold leading-8">
            db-1 디스크가 가득 차서 쓰기가 실패했고, 그 결과 주문 API가 500을 냈다
          </p>
          <div className="mt-5 space-y-3">
            {EVIDENCE.map((e) => {
              const open = openIds.has(e.id);
              return (
                <div
                  key={e.id}
                  className="rounded-md border border-slate-300 p-4"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <p className="flex items-center gap-2 text-sm">
                        {e.label} <SourceTag name={e.tag} />
                      </p>
                      <p className="mt-3 font-mono text-xs text-slate-600">
                        기록 ID: {e.id}
                      </p>
                    </div>
                    <JsonBtn open={open} onClick={() => toggle(e.id)} />
                  </div>
                  {open && (
                    <div className="mt-3 overflow-hidden rounded-md bg-slate-900 text-slate-100">
                      <div className="flex items-center justify-between border-b border-slate-700 px-4 py-2 font-mono text-xs text-slate-300">
                        {e.id}.json
                        <button
                          onClick={async () => {
                            await navigator.clipboard.writeText(
                              JSON.stringify(e.json, null, 2),
                            );
                            setCopied(true);
                            setTimeout(() => setCopied(false), 1200);
                          }}
                          className="rounded border border-slate-500 px-2 py-1"
                        >
                          {copied ? "복사됨" : "복사"}
                        </button>
                      </div>
                      <pre className="overflow-x-auto p-4 font-mono text-xs leading-6">
                        {JSON.stringify(e.json, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </section>

        <Card title="배제한 원인과 이유">
          <div className="space-y-3">
            {EXCLUDED.map((x) => {
              const open = openIds.has(x.id);
              return (
                <div
                  key={x.id}
                  className="rounded-md border border-slate-300 p-4"
                >
                  <div className="flex items-start justify-between gap-3">
                    <h3 className="font-bold line-through">{x.title}</h3>
                    <SourceTag name={x.tag} />
                  </div>
                  <p className="mt-2 text-sm leading-6 text-slate-700">{x.why}</p>
                  <div className="mt-3 flex items-center justify-between gap-3">
                    <p className="font-mono text-xs text-slate-600">
                      기록 ID: {x.id}
                    </p>
                    <JsonBtn open={open} onClick={() => toggle(x.id)} />
                  </div>
                  {open && (
                    <pre className="mt-3 overflow-x-auto rounded-md bg-slate-900 p-4 font-mono text-xs leading-6 text-slate-100">
                      {JSON.stringify({ id: x.id, note: "예시 데이터" }, null, 2)}
                    </pre>
                  )}
                </div>
              );
            })}
          </div>
        </Card>
      </div>

      <Card title="결론 검토" className="mt-6">
        <div className="flex flex-wrap items-end justify-between gap-6">
          <div className="min-w-0 flex-1 text-sm">
            <div className="flex flex-wrap gap-2">
              {CHECKS.map((c, i) => {
                const done = s >= 5 + i;
                const active = s === 4 + i;
                return (
                  <span
                    key={c}
                    className={`inline-flex items-center gap-1.5 rounded border px-2.5 py-1 text-xs transition-colors duration-300 ${
                      done
                        ? "border-slate-900 text-slate-900"
                        : "border-slate-200 text-slate-400"
                    }`}
                  >
                    {done ? (
                      <Check size={12} strokeWidth={3} className="text-emerald-600" />
                    ) : active ? (
                      <Loader2 size={12} className="animate-spin" />
                    ) : (
                      <span className="h-1.5 w-1.5 rounded-full bg-slate-300" />
                    )}
                    {c}
                  </span>
                );
              })}
            </div>
            <p className="mt-4 min-h-6">
              {s >= 9 ? (
                <span className="animate-fade-up">
                  자동 판정 결과: <b>근거 충분 · 재조사 0 / 2회</b>
                </span>
              ) : (
                <span className="text-slate-400">근거를 하나씩 검증하는 중…</span>
              )}
            </p>
            <p className="mt-2 leading-6 text-slate-500">
              부족하면 검토 단계에서 질문을 스스로 만들어 해당 담당에게 보내고 자동으로 다시 조사한다(최대 2회, 사람 입력 없음). 예: “DB 담당: 01:00 전부터 디스크가 차오르고 있었나?” 2회 해도 부족하면{" "}
              <a href="/analysis/uncertain" className="text-slate-900 underline underline-offset-2">
                “원인 불확실” 화면
              </a>
              으로 사람에게 넘긴다.
            </p>
          </div>
          {s >= 9 ? (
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
