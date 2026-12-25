import Link from "next/link";
import { ExampleNotice, RunTitle } from "./RunState";

export function PageHead({
  eyebrow,
  eyebrowExtra,
  sub,
}: {
  eyebrow: string;
  eyebrowExtra?: React.ReactNode;
  sub: React.ReactNode;
}) {
  return (
    <div className="mb-8 animate-fade-up">
      <p className="flex items-center gap-3 text-[13px] font-medium text-slate-500">
        {eyebrow}
        {eyebrowExtra}
      </p>
      <RunTitle />
      <p className="mt-2 text-[15px] text-slate-500">{sub}</p>
      <ExampleNotice className="mt-4" />
    </div>
  );
}

/** 실제 조사 결과가 아니라 미리 써 둔 예시라는 표시 */
export function ExampleBadge({ className = "" }: { className?: string }) {
  return (
    <span
      title="실제 조사 결과가 아니라 미리 써 둔 예시예요"
      className={`inline-block shrink-0 whitespace-nowrap rounded-full bg-amber-100 px-2 py-0.5 align-middle text-[11px] font-medium leading-4 text-amber-800 no-underline ${className}`}
    >
      예시
    </span>
  );
}

export function SeverityBadge({ level }: { level: string }) {
  const tone =
    level === "P1"
      ? "border-red-600 text-red-600"
      : level === "P2"
        ? "border-amber-600 text-amber-600"
        : "border-slate-400 text-slate-500";
  return (
    <span
      className={`inline-block rounded border px-1.5 py-0.5 text-[13px] font-bold leading-none ${tone}`}
    >
      {level}
    </span>
  );
}

export function Card({
  title,
  children,
  className = "",
}: {
  title?: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-lg border border-slate-200 bg-white p-6 ${className}`}
    >
      {title && (
        <h2 className="mb-4 text-[13px] font-semibold text-slate-500">{title}</h2>
      )}
      {children}
    </section>
  );
}

export function Pill({
  children,
  dashed,
}: {
  children: React.ReactNode;
  dashed?: boolean;
  tone?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-xs text-slate-600 ${
        dashed ? "border-dashed border-slate-400" : "border-slate-200 bg-slate-50"
      }`}
    >
      {children}
    </span>
  );
}

export function SourceTag({ name }: { name: string }) {
  return <Pill>{name}</Pill>;
}

export function StatusBadge({ status }: { status: "대기" | "조사 중…" | "완료" }) {
  const map = {
    완료: { dot: "bg-emerald-500", text: "완료", cls: "text-slate-700" },
    "조사 중…": {
      dot: "bg-amber-500 animate-pulse",
      text: "조사 중",
      cls: "text-slate-700",
    },
    대기: { dot: "bg-slate-300", text: "대기", cls: "text-slate-400" },
  }[status];
  return (
    <span className={`inline-flex items-center gap-1.5 text-xs font-medium ${map.cls}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${map.dot}`} />
      {map.text}
    </span>
  );
}

const BTN = {
  primary: "bg-slate-900 text-white hover:bg-slate-700",
  outline:
    "border border-slate-300 bg-white text-slate-900 hover:border-slate-900",
} as const;

export function Btn({
  variant = "primary",
  className = "",
  ...p
}: { variant?: keyof typeof BTN } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      {...p}
      className={`rounded-md px-5 py-2.5 text-sm font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${BTN[variant]} ${className}`}
    />
  );
}

export function LinkBtn({
  href,
  variant = "primary",
  className = "",
  children,
}: {
  href: string;
  variant?: keyof typeof BTN;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <Link
      href={href}
      className={`inline-block rounded-md px-5 py-2.5 text-center text-sm font-semibold transition-colors ${BTN[variant]} ${className}`}
    >
      {children}
    </Link>
  );
}

export function DemoNote() {
  return (
    <p className="rounded-md border border-dashed border-slate-300 px-4 py-3 text-sm text-slate-600">
      <b className="text-slate-900">데모</b> 실제 서버는 건드리지 않는다. 승인하면 준비해 둔 “복구 후 데이터”로 바뀌어 ⑤ 복구 확인 화면에 반영된다.
    </p>
  );
}

export function PlanBox({
  title,
  effect,
  risk,
  undo,
  footer,
}: {
  title: string;
  effect: string;
  risk: string;
  undo: string;
  footer: string;
}) {
  return (
    <div className="rounded-lg border border-slate-900 bg-white p-5">
      <h3 className="text-lg font-semibold">{title}</h3>
      <div className="mt-4 grid divide-slate-200 text-sm md:grid-cols-3 md:divide-x">
        {[
          ["기대 효과", effect],
          ["위험", risk],
          ["되돌리기", undo],
        ].map(([k, v], i) => (
          <div key={k} className={i === 0 ? "pr-4" : "px-4 last:pr-0"}>
            <p className="text-xs font-semibold text-slate-500">{k}</p>
            <p className="mt-1.5 leading-6 text-slate-800">{v}</p>
          </div>
        ))}
      </div>
      <p className="mt-4 border-t border-slate-200 pt-3 text-sm text-slate-500">
        {footer}
      </p>
    </div>
  );
}
