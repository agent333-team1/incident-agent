"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Btn, Card, DemoNote, PageHead, PlanBox } from "@/components/ui";
import { HoldButton, WaitTimer } from "@/components/HoldButton";

const OPTIONS = ["디스크 증설", "배포 롤백", "결제 API 타임아웃·우회 경로", "서비스 재시작"];

export default function ApprovalPage() {
  const router = useRouter();
  const [reason, setReason] = useState("");

  return (
    <div>
      <PageHead
        eyebrowExtra={<WaitTimer />}
        eyebrow="복구 승인 대기 중"
        sub="에이전트는 여기서 멈추고 사람의 승인을 기다린다. 승인 없이는 아무것도 실행하지 않는다."
      />
      <div className="grid items-start gap-6 lg:grid-cols-[1fr_340px]">
        <Card>
          <h2 className="mb-4 text-xs font-bold">추천 복구안</h2>
          <PlanBox
            title="db-1 오래된 로그 정리로 디스크 공간 확보"
            effect="디스크 약 60%로 내려가고 쓰기 재개"
            risk="지울 로그 범위를 잘못 잡으면 필요한 기록 손실"
            undo="정리 전 목록 백업 [방법은 팀이 정할 것]"
            footer="과거 사례 [예시 날짜] “주문 DB 디스크 가득 참” 때 같은 방법으로 복구됐다"
          />
          <p className="mt-6 text-sm font-bold">다른 선택지 (복구 메뉴)</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {OPTIONS.map((o) => (
              <span
                key={o}
                className="rounded-full border border-slate-400 px-3 py-1 text-sm"
              >
                {o}
              </span>
            ))}
          </div>
          <p className="mt-6 text-sm font-bold">반려 사유 (반려할 때만)</p>
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="예: 로그 보관 기간 규정 때문에 삭제 불가"
            className="mt-2 h-24 w-full resize-none rounded-md border border-slate-400 p-3 text-sm"
          />
          <div className="mt-4 flex gap-3">
            <HoldButton onConfirm={() => router.push("/recovery")}>
              승인하고 실행 (길게 누르기)
            </HoldButton>
            <Btn variant="outline" onClick={() => router.push("/approval/alt")}>
              반려
            </Btn>
          </div>
          <p className="mt-3 text-xs text-slate-500">
            되돌리기 어려운 조치라 <b>1초간 길게 눌러야</b> 실행됩니다. (실수 방지)
          </p>
          <div className="mt-4">
            <DemoNote />
          </div>
          <p className="mt-4 text-sm text-slate-600">
            1차 반려 → 에이전트가 사유를 반영해 대안을 내고 다시 승인 요청. 또 반려 → 수동 대응으로 넘기고 보고서만 쓴다.
          </p>
        </Card>

        <div>
          <h2 className="text-xs font-bold">메신저 알림</h2>
          <p className="mt-2 text-sm text-slate-600">
            회사가 쓰는 메신저에 따라 둘 중 하나로 보낸다
          </p>
          <div className="mt-4 space-y-4">
            <div className="animate-fade-up" style={{ animationDelay: "300ms" }}>
            <Card>
              <div className="flex justify-between text-sm">
                <b>A. 버튼 있는 메신저</b>
                <span className="text-slate-600">Slack · Teams 등</span>
              </div>
              <div className="mt-4 flex gap-3">
                <span className="h-10 w-10 shrink-0 rounded border border-dashed border-slate-300" />
                <div className="text-sm leading-6">
                  <b>오류 대응 에이전트</b> <span className="text-slate-600">02:21</span>
                  <p className="mt-2 font-bold">[P1] 주문 API 5xx 급증</p>
                  <p>원인: db-1 디스크 가득 참</p>
                  <p>복구안: 오래된 로그 정리</p>
                  <div className="mt-3 flex gap-2">
                    <span className="rounded-full bg-slate-900 px-3 py-1 text-xs font-bold text-white">
                      승인
                    </span>
                    <span className="rounded-full border border-slate-400 px-3 py-1 text-xs">
                      반려
                    </span>
                    <span className="rounded-full border border-slate-400 px-3 py-1 text-xs">
                      자세히 보기
                    </span>
                  </div>
                </div>
              </div>
              <p className="mt-3 text-xs leading-5 text-slate-600">
                그 자리에서 바로 승인. 누른 사람이 승인 권한이 있는지 서버에서 확인
              </p>
            </Card>
            </div>
            <div className="animate-fade-up" style={{ animationDelay: "700ms" }}>
            <Card>
              <div className="flex justify-between text-sm">
                <b>B. 링크만 되는 곳</b>
                <span className="text-slate-600">웹훅 · 이메일 · 문자</span>
              </div>
              <div className="mt-4 flex gap-3">
                <span className="h-10 w-10 shrink-0 rounded border border-dashed border-slate-300" />
                <div className="text-sm leading-6">
                  <b>오류 대응 에이전트</b> <span className="text-slate-600">02:21</span>
                  <p className="mt-2 font-bold">[P1] 주문 API 5xx 급증</p>
                  <p>승인이 필요합니다</p>
                  <a href="/approval" className="mt-2 inline-block text-slate-900 underline underline-offset-2">
                    승인 화면 열기 →
                  </a>
                </div>
              </div>
              <p className="mt-3 text-xs leading-5 text-slate-600">
                링크를 눌러 이 웹 승인 화면에서 승인
              </p>
            </Card>
            </div>
          </div>
          <p className="mt-4 text-sm leading-6 text-slate-600">
            승인의 본체는 이 웹 화면이다. 데모는 웹 화면만 쓰고 메신저는 나중에 연결한다.
          </p>
        </div>
      </div>
    </div>
  );
}
