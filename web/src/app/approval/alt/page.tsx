"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Btn, Card, DemoNote, PageHead, PlanBox } from "@/components/ui";
import { HoldButton, WaitTimer } from "@/components/HoldButton";

export default function AltApprovalPage() {
  const router = useRouter();
  const [reason, setReason] = useState("");

  return (
    <div>
      <PageHead
        eyebrowExtra={<WaitTimer />}
        eyebrow="대안 승인 대기 중 · 2차 (마지막) 승인 요청"
        sub="1차 반려 사유를 반영해 에이전트가 대안을 냈다. 이번에도 반려하면 수동 대응으로 넘어간다."
      />
      <div className="grid items-start gap-6 lg:grid-cols-[1fr_320px]">
        <Card>
          <div className="rounded-md border border-dashed border-slate-400 p-4 text-sm leading-6">
            <b>1차 반려됨 · [승인자] · 02:22</b>
            <p className="text-slate-700">
              반려한 안: <s>db-1 오래된 로그 정리</s>
            </p>
            <p className="text-slate-700">사유: “로그 보관 기간 규정 때문에 삭제 불가”</p>
          </div>
          <h2 className="mb-3 mt-6 text-xs font-bold">대안 복구안</h2>
          <PlanBox
            title="db-1 디스크 증설"
            effect="공간이 늘어 쓰기 재개, 로그는 그대로 보존"
            risk="증설 중 잠깐 쓰기 지연, 비용 증가"
            undo="쉽게 되돌릴 수 없음 [팀이 정할 것]"
            footer="고른 이유: 반려 사유(로그 삭제 불가)와 부딪히지 않는 안을 복구 메뉴에서 골랐다"
          />
          <p className="mt-6 text-sm font-bold">반려 사유 (반려할 때만)</p>
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="예: 비용 승인이 필요해서 지금은 불가"
            className="mt-2 h-20 w-full resize-none rounded-md border border-slate-400 p-3 text-sm"
          />
          <div className="mt-4 flex gap-3">
            <HoldButton onConfirm={() => router.push("/recovery")}>
              승인하고 실행 (길게 누르기)
            </HoldButton>
            <Btn variant="outline" onClick={() => router.push("/report")}>
              반려 · 수동 대응으로
            </Btn>
          </div>
          <p className="mt-3 text-xs text-slate-500">
            되돌리기 어려운 조치라 <b>1초간 길게 눌러야</b> 실행됩니다. (실수 방지)
          </p>
          <div className="mt-4">
            <DemoNote />
          </div>
        </Card>

        <div>
          <h2 className="text-xs font-bold">또 반려하면</h2>
          <Card className="mt-3">
            <ol className="space-y-3 text-sm leading-6">
              <li>
                <b>1.</b> 에이전트는 더 제안하지 않고 멈춘다
              </li>
              <li>
                <b>2.</b> 메신저로 “사람 대응 필요” 알림
              </li>
              <li>
                <b>3.</b> 지금까지 근거로 보고서 초안을 쓰고, 조치 칸에 “수동 대응”으로 기록
              </li>
            </ol>
          </Card>
          <p className="mt-3 text-sm text-slate-600">대안은 한 번만 낸다</p>
        </div>
      </div>
    </div>
  );
}
