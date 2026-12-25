"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Btn, Card, DemoNote, ExampleBadge, LinkBtn, PageHead, PlanBox } from "@/components/ui";
import { HoldButton, WaitTimer } from "@/components/HoldButton";
import { NoRun, Waiting } from "@/components/RunState";
import { RunbookResult, UsedRunbook } from "@/components/RunbookPanel";
import { hm } from "@/lib/agent";
import { useRun } from "@/lib/run";

export default function ApprovalPage() {
  const router = useRouter();
  const { runId, all, last, approve } = useRun();
  const [reason, setReason] = useState("");
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState<{ round: 1 | 2; decision: "approved" | "rejected" } | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0); // 실패하면 길게 누르기 버튼을 처음 상태로 되돌린다

  const requests = all("approval_requested");
  const decisions = all("approval_decided");
  const request = requests[requests.length - 1];
  const decided = request && decisions.find((d) => d.round === request.round);

  // 이 화면에서 누른 답이 서버에 반영되면 다음 화면으로 넘어간다
  useEffect(() => {
    if (!sent || !decided || decided.round !== sent.round) return;
    if (decided.decision === "approved") router.push("/recovery");
    else if (decided.round === 2) router.push("/report");
  }, [sent, decided, router]);

  if (!runId) return <NoRun />;
  if (!request) {
    if (last("cause_uncertain"))
      return <Waiting text="원인을 정하지 못해 복구안이 없어요. 사람에게 넘겼습니다." back={{ href: "/report", label: "보고서 보기" }} />;
    return <Waiting text="지휘관이 복구안을 준비하는 중이에요…" back={{ href: "/analysis", label: "원인 분석 보기" }} />;
  }

  const cause = last("analysis_done")?.diagnosis.cause;
  const firstRejected = request.round === 2 ? decisions.find((d) => d.round === 1) : undefined;
  const firstPlan = request.round === 2 ? requests.find((r) => r.round === 1)?.plan : undefined;
  const waiting = !decided && !sending && sent?.round !== request.round;

  const answer = async (decision: "approved" | "rejected") => {
    setError("");
    setSending(true);
    try {
      await approve(request.round, decision, decision === "rejected" ? reason.trim() : "");
      setSent({ round: request.round, decision });
      setReason("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "보내지 못했어요");
      setAttempt((a) => a + 1);
    } finally {
      setSending(false);
    }
  };

  return (
    <div>
      <PageHead
        eyebrowExtra={waiting ? <WaitTimer key={request.round} since={request.at} /> : undefined}
        eyebrow={
          decided
            ? decided.decision === "approved"
              ? "승인됨 · 복구 실행 중"
              : "반려됨"
            : request.round === 2
              ? "대안 승인 대기 중 · 2차 (마지막) 승인 요청"
              : "복구 승인 대기 중"
        }
        sub={
          request.round === 2
            ? "1차 반려 사유를 반영해 에이전트가 대안을 냈다. 이번에도 반려하면 수동 대응으로 넘어간다."
            : "에이전트는 여기서 멈추고 사람의 승인을 기다린다. 승인 없이는 아무것도 실행하지 않는다."
        }
      />
      <div className="grid items-start gap-6 lg:grid-cols-[1fr_340px]">
        <Card>
          {firstRejected && firstPlan && (
            <div className="mb-6 rounded-md border border-dashed border-slate-400 p-4 text-sm leading-6">
              <b>1차 반려됨 · {hm(firstRejected.at)}</b>
              <p className="text-slate-700">
                반려한 안: <s>{firstPlan.title}</s>
              </p>
              <p className="text-slate-700">사유: “{firstRejected.reason || "사유 없음"}”</p>
            </div>
          )}
          <h2 className="mb-4 text-xs font-bold">{request.round === 2 ? "대안 복구안" : "추천 복구안"} {request.example && <ExampleBadge className="ml-1" />}</h2>
          <PlanBox
            title={request.plan.title}
            effect={request.plan.effect}
            risk={request.plan.risk}
            undo={request.plan.undo}
            footer={`고른 이유: ${request.plan.reason}`}
          />
          {request.other_options.length > 0 && (
            <>
              <p className="mt-6 text-sm font-bold">다른 선택지</p>
              <div className="mt-2 flex flex-wrap gap-2">
                {request.other_options.map((o) => (
                  <span key={o} className="rounded-full border border-slate-400 px-3 py-1 text-sm">
                    {o}
                  </span>
                ))}
              </div>
            </>
          )}
          <UsedRunbook />

          {decided ? (
            <div className="mt-6 rounded-md border border-slate-300 p-4 text-sm">
              <b>{decided.decision === "approved" ? "승인했어요" : "반려했어요"}</b> · {hm(decided.at)}
              {decided.reason && <p className="mt-1 text-slate-600">사유: {decided.reason}</p>}
              <div className="mt-3">
                {decided.decision === "approved" ? (
                  <LinkBtn href="/recovery">복구 확인 보기 →</LinkBtn>
                ) : decided.round === 2 ? (
                  <LinkBtn href="/report">수동 대응 · 보고서 보기 →</LinkBtn>
                ) : (
                  <p className="text-slate-500">에이전트가 대안을 준비하는 중이에요…</p>
                )}
              </div>
              {decided.decision === "approved" && (
                <div className="mt-4 border-t border-slate-200 pt-4">
                  <RunbookResult />
                </div>
              )}
            </div>
          ) : (
            <>
              <p className="mt-6 text-sm font-bold">반려 사유 (반려할 때만)</p>
              <textarea
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="예: 지금은 결제 설정을 건드릴 수 없음"
                className="mt-2 h-24 w-full resize-none rounded-md border border-slate-400 p-3 text-sm"
              />
              <div className="mt-4 flex gap-3">
                <HoldButton key={`${request.round}-${attempt}`} onConfirm={() => answer("approved")}>
                  승인하고 실행 (길게 누르기)
                </HoldButton>
                <Btn variant="outline" disabled={sending} onClick={() => answer("rejected")}>
                  {request.round === 2 ? "반려 · 수동 대응으로" : "반려"}
                </Btn>
              </div>
              {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
              <p className="mt-3 text-xs text-slate-500">
                되돌리기 어려운 조치라 <b>1초간 길게 눌러야</b> 실행됩니다. (실수 방지)
              </p>
            </>
          )}
          <div className="mt-4">
            <DemoNote />
          </div>
          <p className="mt-4 text-sm text-slate-600">
            1차 반려 → 에이전트가 사유를 반영해 대안을 내고 다시 승인 요청. 또 반려 → 수동 대응으로 넘기고 보고서만 쓴다.
          </p>
        </Card>

        <div>
          <h2 className="text-xs font-bold">메신저 알림</h2>
          <p className="mt-2 text-sm text-slate-600">회사가 쓰는 메신저에 따라 둘 중 하나로 보낸다 (아직 연결 안 함)</p>
          <div className="mt-4 space-y-4">
            <Card>
              <div className="flex justify-between text-sm">
                <b>A. 버튼 있는 메신저</b>
                <span className="text-slate-600">Slack · Teams 등</span>
              </div>
              <div className="mt-4 flex gap-3">
                <span className="h-10 w-10 shrink-0 rounded border border-dashed border-slate-300" />
                <div className="text-sm leading-6">
                  <b>오류 대응 에이전트</b> <span className="text-slate-600">{hm(request.at)}</span>
                  {cause && <p className="mt-2">원인: {cause}</p>}
                  <p>복구안: {request.plan.title}</p>
                  <div className="mt-3 flex gap-2">
                    <span className="rounded-full bg-slate-900 px-3 py-1 text-xs font-bold text-white">승인</span>
                    <span className="rounded-full border border-slate-400 px-3 py-1 text-xs">반려</span>
                    <span className="rounded-full border border-slate-400 px-3 py-1 text-xs">자세히 보기</span>
                  </div>
                </div>
              </div>
            </Card>
            <Card>
              <div className="flex justify-between text-sm">
                <b>B. 링크만 되는 곳</b>
                <span className="text-slate-600">웹훅 · 이메일 · 문자</span>
              </div>
              <div className="mt-4 flex gap-3">
                <span className="h-10 w-10 shrink-0 rounded border border-dashed border-slate-300" />
                <div className="text-sm leading-6">
                  <b>오류 대응 에이전트</b> <span className="text-slate-600">{hm(request.at)}</span>
                  <p className="mt-2">승인이 필요합니다</p>
                  <span className="mt-2 inline-block text-slate-900 underline underline-offset-2">승인 화면 열기 →</span>
                </div>
              </div>
            </Card>
          </div>
          <p className="mt-4 text-sm leading-6 text-slate-600">
            승인의 본체는 이 웹 화면이다. 데모는 웹 화면만 쓰고 메신저는 나중에 연결한다.
          </p>
        </div>
      </div>
    </div>
  );
}
