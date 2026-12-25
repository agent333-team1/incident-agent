"use client";

import Link from "next/link";
import { Loader2 } from "lucide-react";
import { useRun } from "@/lib/run";
import { exampleParts } from "@/lib/agent";
import { alertText } from "@/lib/alertText";
import { ExampleBadge, SeverityBadge } from "./ui";

/** 화면 제목: 지금 조사 중인 알림의 심각도와 이름 */
export function RunTitle() {
  const { last } = useRun();
  const alert = last("alert_received")?.alert;
  const text = alert && alertText(alert);
  const severity = last("router_decision")?.severity;
  return (
    <h1 className="mt-3 flex items-center gap-3 text-[28px] font-semibold tracking-tight">
      {severity && <SeverityBadge level={severity} />}
      {text ? `${text.service} · ${text.what}` : "조사 정보를 기다리는 중"}
    </h1>
  );
}

/** 이 조사에서 무엇이 예시인지 알려 준다. 서버가 붙인 표시(example)만 보므로, 진짜로 바뀐 단계는 저절로 빠진다 */
export function ExampleNotice({ className = "" }: { className?: string }) {
  const { events } = useRun();
  const parts = exampleParts(events);
  if (parts.length === 0) return null;
  return (
    <p className={`rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm leading-6 text-slate-700 ${className}`}>
      <ExampleBadge className="mr-2" />
      <b className="text-amber-800">실제 조사 결과가 아닌 값이 섞여 있어요:</b> {parts.join(", ")}
    </p>
  );
}

/** 조사를 아직 시작하지 않았을 때 */
export function NoRun() {
  return (
    <div className="rounded-lg border border-dashed border-slate-300 bg-white p-12 text-center">
      <p className="text-[15px] font-semibold">진행 중인 조사가 없어요</p>
      <p className="mt-2 text-sm text-slate-500">① 알림 화면에서 알림을 보내면 에이전트가 조사를 시작합니다.</p>
      <Link
        href="/"
        className="mt-6 inline-block rounded-md bg-slate-900 px-5 py-2.5 text-sm font-semibold text-white hover:bg-slate-700"
      >
        알림 보내러 가기
      </Link>
    </div>
  );
}

/** 이 단계의 이벤트가 아직 오지 않았을 때 */
export function Waiting({ text, back }: { text: string; back?: { href: string; label: string } }) {
  const { connection } = useRun();
  const lost = connection === "lost";
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-12 text-center">
      {lost ? (
        <>
          <p className="text-[15px] font-semibold text-red-600">에이전트 서버와 연결이 끊겼어요</p>
          <p className="mt-2 text-sm text-slate-500">
            서버가 다시 켜져 조사 기록이 사라졌을 수 있습니다. 알림 화면에서 다시 시작해 주세요.
          </p>
          <Link href="/" className="mt-6 inline-block text-sm font-semibold underline underline-offset-2">
            알림 화면으로
          </Link>
        </>
      ) : (
        <>
          <Loader2 size={20} className="mx-auto animate-spin text-slate-400" />
          <p className="mt-3 text-sm text-slate-500">{text}</p>
          {back && (
            <Link href={back.href} className="mt-4 inline-block text-sm font-semibold underline underline-offset-2">
              {back.label}
            </Link>
          )}
        </>
      )}
    </div>
  );
}
