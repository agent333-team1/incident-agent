"use client";

// 지금 보고 있는 조사 한 건의 상태. 모든 화면이 같은 이벤트 목록을 나눠 쓴다.
// 조사 번호는 sessionStorage 에 두어서 새로고침해도 이어서 본다 (서버가 처음부터 다시 보내 준다).

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  type AgentEvent,
  type EventOf,
  type StartRequest,
  sendApproval,
  startInvestigation,
  statusUrl,
} from "./agent";
import { localizeEvent } from "./localTime";

const STORAGE_KEY = "incident-agent:run";

export type Connection = "idle" | "connecting" | "open" | "reconnecting" | "done" | "lost";

// 브라우저가 다시 붙다가 한 번 실패하면 EventSource 는 아예 닫히고 다시 시도하지 않는다 (이슈 #44).
// 그래서 닫히면 직접 새로 연결한다. 간격을 늘려 가며 이만큼 시도하고, 그래도 안 되면 "연결 끊김"으로 둔다.
const RETRY_DELAYS_MS = [1000, 2000, 4000, 8000, 15000, 30000];

type RunState = {
  runId: string | null;
  events: AgentEvent[];
  connection: Connection;
  start: (req: StartRequest) => Promise<string>;
  /** 이미 서버에 있는 조사를 따라간다 (조사 목록에서 고를 때) */
  follow: (runId: string) => void;
  approve: (round: 1 | 2, decision: "approved" | "rejected", reason?: string) => Promise<void>;
  reset: () => void;
};

const RunContext = createContext<RunState | null>(null);

export function RunProvider({ children }: { children: React.ReactNode }) {
  const [runId, setRunId] = useState<string | null>(null);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [connection, setConnection] = useState<Connection>("idle");
  const source = useRef<EventSource | null>(null);
  const exampleAlert = useRef(false);

  const retry = useRef<{ attempt: number; timer: ReturnType<typeof setTimeout> | null }>({ attempt: 0, timer: null });
  // 다시 연결할 때 부를 open. open 이 자기 자신을 직접 부르지 않게 ref 로 건넨다
  const reopen = useRef<(id: string) => void>(() => {});

  const close = () => {
    source.current?.close();
    source.current = null;
    if (retry.current.timer) clearTimeout(retry.current.timer);
    retry.current = { attempt: 0, timer: null };
  };

  // 연결 하나를 연다. 다시 연결할 때도 이걸 쓴다.
  // 새 EventSource 는 서버가 처음부터 다시 보내므로, 이미 받은 이벤트는 seq 로 거른다.
  const open = useCallback((id: string) => {
    const es = new EventSource(statusUrl(id));
    source.current = es;
    es.onopen = () => {
      retry.current.attempt = 0;
      setConnection("open");
    };
    es.onmessage = (m) => {
      const raw = JSON.parse(m.data) as AgentEvent;
      if (raw.type === "alert_received") exampleAlert.current = !!raw.example;
      // 예시 알림의 기록은 처음부터 한국 시각이라 바꾸지 않는다
      const event = exampleAlert.current ? raw : localizeEvent(raw);
      setEvents((prev) => (prev.length && prev[prev.length - 1].seq >= event.seq ? prev : [...prev, event]));
      if (event.type === "finished") {
        es.close();
        setConnection("done");
      }
    };
    es.onerror = () => {
      // CONNECTING 이면 브라우저가 알아서 다시 붙는 중이다
      if (es.readyState !== EventSource.CLOSED) {
        setConnection((c) => (c === "done" ? c : "connecting"));
        return;
      }
      // CLOSED: 브라우저는 더 시도하지 않는다. 끝난 조사가 아니면 직접 다시 연결한다
      if (source.current !== es) return; // 이미 다른 조사로 옮겼다
      const delay = RETRY_DELAYS_MS[retry.current.attempt];
      if (delay === undefined) {
        setConnection((c) => (c === "done" ? c : "lost"));
        return;
      }
      retry.current.attempt += 1;
      setConnection((c) => (c === "done" ? c : "reconnecting"));
      retry.current.timer = setTimeout(() => {
        retry.current.timer = null;
        if (source.current === es) reopen.current(id);
      }, delay);
    };
  }, []);

  useEffect(() => {
    reopen.current = open;
  }, [open]);

  const connect = useCallback(
    (id: string) => {
      close();
      setEvents([]);
      setConnection("connecting");
      open(id);
    },
    [open],
  );

  useEffect(() => {
    const saved = sessionStorage.getItem(STORAGE_KEY);
    // 브라우저 저장소는 화면을 그린 뒤에만 읽을 수 있어서 effect 안에서 연결을 시작한다
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (saved) setRunId(saved);
    if (saved) connect(saved);
    return close;
  }, [connect]);

  const follow = useCallback(
    (id: string) => {
      sessionStorage.setItem(STORAGE_KEY, id);
      setRunId(id);
      connect(id);
    },
    [connect],
  );

  const start = useCallback(
    async (req: StartRequest) => {
      const { run_id } = await startInvestigation(req);
      follow(run_id);
      return run_id;
    },
    [follow],
  );

  const approve = useCallback(
    async (round: 1 | 2, decision: "approved" | "rejected", reason = "") => {
      if (!runId) throw new Error("진행 중인 조사가 없습니다");
      await sendApproval(runId, round, decision, reason);
    },
    [runId],
  );

  const reset = useCallback(() => {
    close();
    sessionStorage.removeItem(STORAGE_KEY);
    setRunId(null);
    setEvents([]);
    setConnection("idle");
  }, []);

  const value = useMemo(
    () => ({ runId, events, connection, start, follow, approve, reset }),
    [runId, events, connection, start, follow, approve, reset],
  );
  return <RunContext.Provider value={value}>{children}</RunContext.Provider>;
}

export function useRun() {
  const ctx = useContext(RunContext);
  if (!ctx) throw new Error("RunProvider 안에서만 쓸 수 있습니다");
  const { events } = ctx;
  return {
    ...ctx,
    /** 이 종류의 이벤트 전부 (온 순서) */
    all: <T extends AgentEvent["type"]>(type: T) => events.filter((e): e is EventOf<T> => e.type === type),
    /** 이 종류의 가장 최근 이벤트 */
    last: <T extends AgentEvent["type"]>(type: T) =>
      events.findLast((e): e is EventOf<T> => e.type === type),
  };
}
