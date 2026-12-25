"use client";

// 실제 장애를 켜는 버튼들. 켜면 서버가 조사도 함께 시작하므로 바로 조사 화면으로 옮겨 간다.
// 한 번에 하나만 켤 수 있고, 실수로 누르지 않게 고른 뒤 한 번 더 확인한다.

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, Lock, TriangleAlert } from "lucide-react";
import {
  AUTO_OFF_SEC,
  FAULT_EFFECT,
  type Fault,
  NO_EFFECT,
  listFaults,
  resetFaults,
  turnOffFault,
  turnOnFault,
} from "@/lib/faults";
import { useRun } from "@/lib/run";
import { Btn } from "./ui";

const REFRESH_MS = 5000;

const message = (e: unknown, fallback: string) => (e instanceof Error && e.message ? e.message : fallback);

/** 자동으로 꺼질 때까지 남은 시간. 서버 밖에서 켠 장애는 켠 시각이 없고 자동으로 꺼지지도 않는다 */
function AutoOff({ onAt }: { onAt: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  if (!onAt) return <>다른 곳에서 켠 장애라 자동으로 꺼지지 않아요</>;
  const left = Math.ceil((new Date(onAt).getTime() + AUTO_OFF_SEC * 1000 - now) / 1000);
  if (left <= 0) return <>자동으로 꺼질 시간이 지났어요. 계속 켜져 있으면 직접 꺼 주세요</>;
  const s = Math.min(left, AUTO_OFF_SEC);
  return (
    <span className="tabular-nums">
      {Math.floor(s / 60)}분 {String(s % 60).padStart(2, "0")}초 뒤 자동으로 꺼짐
    </span>
  );
}

export function FaultSwitch() {
  const router = useRouter();
  const { follow } = useRun();
  const [faults, setFaults] = useState<Fault[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState<"on" | "off" | null>(null);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const latest = useRef(0); // 늦게 온 옛 응답이 새 상태를 덮지 않게 한다

  const load = useCallback(() => {
    const seq = ++latest.current;
    return listFaults().then(
      (items) => {
        if (seq !== latest.current) return;
        setFaults(items);
        setLoadError("");
      },
      (e) => {
        if (seq === latest.current) setLoadError(message(e, "장애 목록을 불러오지 못했어요"));
      },
    );
  }, []);

  useEffect(() => {
    const seq = latest;
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      seq.current++; // 화면을 떠난 뒤 온 응답은 버린다
      clearInterval(timer);
    };
  }, [load]);

  const active = faults?.filter((f) => f.active) ?? [];
  const target = active.length === 0 ? faults?.find((f) => f.id === selected) : undefined;
  const locked = busy !== null || active.length > 0 || loadError !== "";

  const turnOn = async (fault: Fault) => {
    setBusy("on");
    setError("");
    setNotice("");
    try {
      const { run_id } = await turnOnFault(fault.id);
      setSelected(null);
      if (run_id) {
        // 화면을 옮겨도 이 컴포넌트의 상태는 남는다 (cacheComponents). 풀지 않으면 돌아왔을 때 버튼이 계속 잠겨 있다
        setBusy(null);
        follow(run_id);
        router.push("/investigate");
        return;
      }
      // 버튼은 장애만 켠다. 조사는 감시 프로그램이 증상을 감지하면 시작한다 (이슈 #44)
      setNotice("장애를 켰어요. 증상이 감지되면 조사가 자동으로 시작돼요. 보통 1~2분 걸리고, 아래 조사 목록에 나타나요.");
    } catch (e) {
      setError(`장애를 켜지 못했어요. ${message(e, "")}`);
    }
    await load();
    setBusy(null);
  };

  const turnOff = async (request: () => Promise<unknown>) => {
    setBusy("off");
    setError("");
    setNotice("");
    try {
      await request();
    } catch (e) {
      setError(`장애를 끄지 못했어요. ${message(e, "")}`);
    }
    await load();
    setBusy(null);
  };

  return (
    <section className="mt-8 rounded-lg border border-slate-200 bg-white p-7" aria-labelledby="fault-title">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="fault-title" className="text-[13px] font-semibold text-slate-500">
          시나리오 고르기
        </h2>
        <span className="ml-auto text-xs text-slate-400">켠 뒤 {AUTO_OFF_SEC / 60}분이 지나면 자동으로 꺼짐</span>
      </div>

      {active.length === 0 && (
        <div className="mt-4 flex items-start gap-3 rounded-lg border border-amber-300 bg-amber-50 px-5 py-4 text-sm">
          <TriangleAlert size={18} className="mt-0.5 shrink-0 text-amber-600" aria-hidden />
          <p className="leading-6 text-slate-700">
            <b className="text-amber-800">장애는 한 번에 하나만 켤 수 있어요.</b> 팀이 함께 쓰는 장비라, 하나가 켜져 있으면 모든
            팀원의 버튼이 잠겨요.
          </p>
        </div>
      )}

      {active.map((f) => (
        <div
          key={f.id}
          className="mt-4 flex flex-wrap items-center gap-3 rounded-lg border border-red-300 bg-red-50 px-5 py-4 text-sm"
        >
          <span className="h-2 w-2 animate-pulse rounded-full bg-red-500" />
          <b className="text-red-700">{f.name} 켜짐</b>
          <span className="text-slate-600">
            <AutoOff onAt={f.on_at} />
          </span>
          <Btn
            variant="outline"
            className="ml-auto"
            disabled={busy !== null}
            onClick={() => turnOff(() => turnOffFault(f.id))}
          >
            {busy === "off" ? "끄는 중…" : "장애 끄기"}
          </Btn>
        </div>
      ))}
      {active.length > 1 && (
        <Btn variant="outline" className="mt-3" disabled={busy !== null} onClick={() => turnOff(resetFaults)}>
          모두 끄기
        </Btn>
      )}
      {active.length > 0 && (
        <p role="status" className="mt-3 flex items-start gap-2 text-sm leading-6 text-slate-700">
          <Lock size={16} className="mt-1 shrink-0 text-slate-500" aria-hidden />
          <span>
            <b>한 번에 하나만 켤 수 있어서 다른 장애는 잠겼어요.</b> 다른 팀원이 시험 중일 수 있으니, 끄기 전에 확인해 주세요.
          </span>
        </p>
      )}

      {loadError && (
        <p role="alert" className="mt-4 text-sm text-red-600">
          장애 스위치 서버에 연결하지 못했어요. {loadError}
        </p>
      )}
      {faults === null && !loadError && <p className="mt-6 text-sm text-slate-400">불러오는 중…</p>}

      <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {faults?.map((f) => {
          const noEffect = NO_EFFECT.has(f.id);
          const on = f.id === target?.id;
          return (
            <button
              key={f.id}
              type="button"
              aria-pressed={on}
              disabled={locked || noEffect}
              onClick={() => {
                setSelected(on ? null : f.id);
                setError("");
                setNotice("");
              }}
              className={`rounded-lg border px-4 py-3 text-left transition-colors disabled:cursor-not-allowed ${
                f.active
                  ? "border-red-300 bg-red-50"
                  : on
                    ? "border-slate-900 bg-slate-50"
                    : "border-slate-200 bg-white enabled:hover:border-slate-400 disabled:opacity-50"
              }`}
            >
              <span className="block text-sm font-semibold">{f.name}</span>
              <span className="mt-1 block text-xs leading-5 text-slate-500">
                {noEffect ? "팀 장비에서는 켜도 장애가 나지 않아요" : FAULT_EFFECT[f.id]}
              </span>
            </button>
          );
        })}
      </div>

      {target && (
        <div className="mt-5 flex flex-wrap items-center gap-3 rounded-lg border border-slate-900 px-5 py-4 text-sm">
          <span>
            <b>{target.name}</b> 장애를 실제로 켤까요? 팀이 함께 쓰는 장비에 바로 반영돼요.
          </span>
          <span className="ml-auto flex gap-2">
            <Btn variant="outline" disabled={busy !== null} onClick={() => setSelected(null)}>
              취소
            </Btn>
            <Btn disabled={locked} onClick={() => turnOn(target)}>
              {busy === "on" ? (
                <span className="inline-flex items-center gap-2">
                  <Loader2 size={15} className="animate-spin" /> 켜는 중…
                </span>
              ) : (
                "장애 켜기"
              )}
            </Btn>
          </span>
        </div>
      )}
      {notice && (
        <p role="status" className="mt-4 text-sm text-sky-700">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-4 text-sm text-red-600">
          {error}
        </p>
      )}
    </section>
  );
}
