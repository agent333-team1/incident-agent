"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { FaultSwitch } from "@/components/FaultSwitch";
import { InvestigationList } from "@/components/InvestigationList";
import type { StartRequest } from "@/lib/agent";
import { useRun } from "@/lib/run";

type Fake = NonNullable<StartRequest["fake"]>;

// 장애를 내지 않고 화면 흐름만 볼 때 쓰는 가짜 조사. 결말 두 가지 중에 고른다.
const FAKES: { id: Fake; label: string }[] = [
  { id: "found", label: "원인을 찾는 경우" },
  { id: "uncertain", label: "원인 불확실" },
];

function FakeRuns() {
  const router = useRouter();
  const { start } = useRun();
  const [sending, setSending] = useState<Fake | null>(null);
  const [error, setError] = useState("");

  const send = async (fake: Fake) => {
    setError("");
    setSending(fake);
    try {
      await start({ fake });
      router.push("/investigate");
    } catch (e) {
      setSending(null);
      setError(`에이전트 서버에 조사를 시작하지 못했어요. ${e instanceof Error ? e.message : ""}`);
    }
  };

  return (
    <div className="mt-4 flex flex-wrap items-center gap-2 px-1 text-[13px] text-slate-500">
      <span className="mr-1">장애 없이 화면만 보기 (예시 알림)</span>
      {FAKES.map((f) => (
        <button
          key={f.id}
          type="button"
          disabled={sending !== null}
          onClick={() => send(f.id)}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 transition-colors hover:border-slate-500 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {sending === f.id ? "시작하는 중…" : f.label}
        </button>
      ))}
      {error && (
        <p role="alert" className="w-full text-red-600">
          {error}
        </p>
      )}
    </div>
  );
}

export default function Home() {
  return (
    <div>
      <div className="animate-fade-up">
        <h1 className="text-[28px] font-semibold tracking-tight">데모 시작</h1>
        <p className="mt-2 text-[15px] text-slate-500">
          장애 시나리오를 고르면 팀 장비의 데모 쇼핑몰에 진짜 장애가 나고, 감시 프로그램이 증상을 감지하면 에이전트가 자동으로 조사를 시작한다.
        </p>
      </div>

      <FaultSwitch />
      <FakeRuns />
      <InvestigationList />
    </div>
  );
}
