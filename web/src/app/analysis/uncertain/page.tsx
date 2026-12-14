"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Btn, Card, PageHead, Pill } from "@/components/ui";

const CANDIDATES = [
  {
    name: "db-1 디스크 부족",
    pro: "API 에러 대부분이 DB 쓰기 실패",
    con: "02:00~02:15 디스크 지표 기록이 비어 있음",
    status: "미확정",
  },
  {
    name: "DB 연결 고갈",
    pro: "연결 대기 시간 증가",
    con: "연결 수 기록이 없음",
    status: "미확정",
  },
  {
    name: "02:08 배포 v2.4.1",
    pro: "시간이 겹침",
    con: "변경 내용이 DB와 무관",
    status: "배제",
    struck: true,
  },
];

const RETRIES = [
  { n: 1, q: "02:00 전후 디스크 지표가 있나?", r: "해당 구간 기록 없음" },
  { n: 2, q: "DB 로그에 공간 부족 오류가 있나?", r: "로그 파일이 비어 있음" },
];

const AGENTS = ["DB", "App", "Infra", "그 외"];
const EXTRAS = ["트래픽 급증", "설정 변경", "외부 서비스 장애", "데이터 이상", "인증서·키 만료", "보안 이상"];

export default function UncertainPage() {
  const router = useRouter();
  const [agent, setAgent] = useState("DB");
  const [question, setQuestion] = useState("");
  const [checked, setChecked] = useState<Set<string>>(new Set(["트래픽 급증"]));
  const [msg, setMsg] = useState("");

  return (
    <div>
      <PageHead
        eyebrow="원인 분석 · 자동 재조사 2 / 2회 끝남"
        eyebrowExtra={
          <span className="rounded-full border-2 border-dashed border-slate-900 px-4 py-1.5 text-sm font-bold">
            ? 원인 불확실
          </span>
        }
        sub="근거가 부족해서 원인을 지어내지 않고 사람에게 넘겼다. 다음에 할 일을 고른다."
      />

      <div className="grid items-start gap-6 lg:grid-cols-[1fr_340px]">
        <Card title="지금까지 알게 된 것">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-slate-300 text-slate-600">
                <th className="py-3 pr-3 font-medium">원인 후보</th>
                <th className="py-3 pr-3 font-medium">맞다는 근거</th>
                <th className="py-3 pr-3 font-medium">부족하거나 반대인 근거</th>
                <th className="py-3 font-medium">상태</th>
              </tr>
            </thead>
            <tbody>
              {CANDIDATES.map((c) => (
                <tr key={c.name} className="border-b border-slate-200 last:border-0">
                  <td className={`py-4 pr-3 font-bold ${c.struck ? "line-through" : ""}`}>
                    {c.name}
                  </td>
                  <td className="py-4 pr-3">{c.pro}</td>
                  <td className="py-4 pr-3">{c.con}</td>
                  <td className="py-4">
                    <Pill>{c.status}</Pill>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card title="자동 재조사 기록">
          <div className="space-y-3">
            {RETRIES.map((r) => (
              <div
                key={r.n}
                className="rounded-md border border-dashed border-slate-400 p-4 text-sm leading-6"
              >
                <b>{r.n}회</b> 결론 검토 → DB 담당
                <p>“{r.q}”</p>
                <p>→ {r.r}</p>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <h2 className="mb-4 mt-10 font-bold">다음에 할 일 고르기</h2>
      <div className="grid items-stretch gap-4 md:grid-cols-3">
        <Card className="flex flex-col">
          <h3 className="font-bold">① 한 번 더 조사</h3>
          <p className="mt-2 text-sm text-slate-600">
            사람이 담당과 질문을 직접 정한다. 자동 한도와 따로 센다.
          </p>
          <p className="mt-4 text-sm font-bold">물어볼 담당</p>
          <div className="mt-2 grid grid-cols-4 gap-2">
            {AGENTS.map((a) => (
              <button
                key={a}
                onClick={() => setAgent(a)}
                className={`rounded-md border py-2 text-sm ${
                  agent === a
                    ? "border-slate-900 bg-slate-900 text-white"
                    : "border-slate-400 bg-white"
                }`}
              >
                {a}
              </button>
            ))}
          </div>
          <p className="mt-4 text-sm font-bold">질문</p>
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="예: db-1 백업 서버 디스크 기록도 봐줘"
            className="mt-2 h-24 w-full resize-none rounded-md border border-slate-400 p-3 text-sm"
          />
          <p className="mt-2 text-xs text-slate-600">
            사람 요청 0 / [최대 횟수는 팀이 정할 것]
          </p>
          <Btn
            className="mt-auto w-full py-3"
            disabled={!question.trim()}
            onClick={() => setMsg(`${agent} 담당에게 질문을 보냈습니다 (데모)`)}
          >
            이 질문으로 조사
          </Btn>
        </Card>

        <Card className="flex flex-col">
          <h3 className="font-bold">② 범위 넓혀 재조사</h3>
          <p className="mt-2 text-sm text-slate-600">
            세 담당 범위 밖의 항목을 켜고 다시 조사한다.
          </p>
          <p className="mt-4 text-sm font-bold">추가로 볼 항목</p>
          <div className="mt-3 space-y-2">
            {EXTRAS.map((x) => (
              <label key={x} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={checked.has(x)}
                  onChange={() =>
                    setChecked((p) => {
                      const n = new Set(p);
                      if (n.has(x)) n.delete(x);
                      else n.add(x);
                      return n;
                    })
                  }
                  className="h-4 w-4 accent-blue-600"
                />
                {x}
              </label>
            ))}
          </div>
          <Btn
            variant="outline"
            className="mt-auto w-full py-3"
            disabled={checked.size === 0}
            onClick={() => setMsg(`${checked.size}개 항목으로 재조사를 시작했습니다 (데모)`)}
          >
            켠 항목으로 재조사
          </Btn>
        </Card>

        <Card className="flex flex-col">
          <h3 className="font-bold">③ 수동 대응으로 전환</h3>
          <p className="mt-2 text-sm text-slate-600">
            사람이 직접 조사하고 조치한다. 에이전트는 더 조사하지 않고, 지금까지 모은 근거로 보고서 초안만 쓴다.
          </p>
          <p className="mt-4 rounded-md border border-dashed border-slate-400 px-4 py-3 text-sm text-slate-700">
            보고서에 “원인 불확실 · 수동 대응”으로 기록
          </p>
          <Btn
            variant="outline"
            className="mt-auto w-full py-3"
            onClick={() => router.push("/report")}
          >
            수동 대응으로 넘기기
          </Btn>
        </Card>
      </div>
      {msg && <p className="mt-4 text-sm text-slate-600">{msg}</p>}
    </div>
  );
}
