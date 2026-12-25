"use client";

import { useState } from "react";
import type { AgentRecord } from "@/lib/agent";
import { plainRecord } from "@/lib/plainText";
import { ExampleBadge } from "./ui";

/** 근거 기록 하나. 기록 ID 와 원본 JSON 을 보여 준다 */
export function EvidenceItem({
  id,
  record,
  label,
  tag,
  defaultOpen = false,
  example = false,
}: {
  id: string;
  record?: AgentRecord;
  label?: React.ReactNode;
  tag?: string;
  defaultOpen?: boolean;
  example?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const [copied, setCopied] = useState(false);
  const json = JSON.stringify(record ?? { id, note: "이번 조사에서 받은 기록에 없음" }, null, 2);
  return (
    <div className="rounded-md border border-slate-300 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 text-sm">
            {label ?? (record ? plainRecord(record) : id)}
            {example && <ExampleBadge />}
            {tag && (
              <span className="inline-flex items-center rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-xs text-slate-600">
                {tag}
              </span>
            )}
          </p>
          <p className="mt-2 break-all font-mono text-xs text-slate-600">기록 ID: {id}</p>
        </div>
        <button
          onClick={() => setOpen((v) => !v)}
          className="shrink-0 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-[13px] font-medium hover:border-slate-900"
        >
          {open ? "원문 접기" : "원문 보기"}
        </button>
      </div>
      {open && (
        <div className="mt-3 overflow-hidden rounded-md bg-slate-900 text-slate-100">
          <div className="flex items-center justify-between border-b border-slate-700 px-4 py-2 font-mono text-xs text-slate-300">
            {id}.json
            <button
              onClick={async () => {
                await navigator.clipboard.writeText(json);
                setCopied(true);
                setTimeout(() => setCopied(false), 1200);
              }}
              className="rounded border border-slate-500 px-2 py-1"
            >
              {copied ? "복사됨" : "복사"}
            </button>
          </div>
          <pre className="overflow-x-auto p-4 font-mono text-xs leading-6">{json}</pre>
        </div>
      )}
    </div>
  );
}
