"use client";

// RunBook 관리 화면 (이슈 #49).
// RunBook = 사람이 승인한 조사에서 뽑아 둔 "이런 증상이면 원인은 이것, 이렇게 고쳤다" 카드.
// 서비스 AI 가 같은 장애가 다시 오면 이 카드를 찾아 참고한다. 여기서 카드를 보고, 고치고, 지우고, 직접 넣는다.

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { Btn, Card } from "@/components/ui";
import { toLocalTimes } from "@/lib/localTime";
import { easyWords } from "@/lib/plainText";
import {
  EDITABLE,
  FIELD_LABEL,
  LIST_LIMIT,
  RunbookError,
  createCard,
  deleteCard,
  getCard,
  listCards,
  loadAdminKey,
  saveAdminKey,
  subscribeAdminKey,
  updateCard,
  type EditableField,
  type NewCard,
  type RunbookEntry,
} from "@/lib/runbook";

type Mode = "view" | "edit" | "new";
type Notice = { tone: "ok" | "error"; text: string } | null;
type Draft = Record<EditableField, string>;
type NewDraft = Draft & { service: string; rule: string; signature: string };

const EMPTY_DRAFT: Draft = { symptom: "", cause: "", confusable: "", how_to_check: "", resolution: "" };
const EMPTY_NEW: NewDraft = { ...EMPTY_DRAFT, service: "", rule: "", signature: "" };
const RULES = ["span_error_ratio", "span_p95_latency", "manual"]; // 감시 프로그램 경보 규칙 (직접 입력도 된다)

const FIELD_HINT: Record<EditableField, string> = {
  symptom: "예: checkout 에러율이 오르고 주문이 실패함",
  cause: "예: payment 가 Charge 요청을 \"Invalid token\" 으로 거절",
  confusable: "예: checkout 이 먼저 경보가 울리지만 원인이 아님",
  how_to_check: "예: payment 의 warn 로그에서 Invalid token 확인",
  resolution: "예: payment 를 마지막 정상 설정으로 되돌리기",
};

function when(at: string) {
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return at;
  return d.toLocaleString("ko-KR", { timeZone: "Asia/Seoul", dateStyle: "short", timeStyle: "short" });
}

function sourceText(source: string) {
  if (source === "manual") return "사람이 직접 추가";
  if (source === "seed") return "미리 넣은 사례 카드";
  return `조사 ${source} 에서 처음 저장`;
}

/** 카드 글을 보여 줄 때만: 글 속 서버 시각(UTC)은 한국 시간으로, 어려운 말은 쉽게. 수정 칸에는 원문을 둔다 */
function shown(card: RunbookEntry, text: string | null | undefined) {
  return text ? easyWords(toLocalTimes(text, card.created_at)) : "";
}

/** 승인 횟수. 사람이 직접 넣은 카드는 승인받은 조사가 없어서 "직접 추가"로 보여 준다 */
function hitsText(card: RunbookEntry) {
  return card.source === "manual" ? "직접 추가" : `승인 ${card.hits}번`;
}

function errorText(e: unknown) {
  return e instanceof RunbookError ? e.message : "알 수 없는 오류가 났어요.";
}

function toDraft(card: RunbookEntry): Draft {
  return Object.fromEntries(EDITABLE.map((f) => [f, card[f] ?? ""])) as Draft;
}

export default function RunbookPage() {
  const [cards, setCards] = useState<RunbookEntry[] | null>(null);
  const [listError, setListError] = useState("");
  const [service, setService] = useState("");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<RunbookEntry | null>(null);
  const [mode, setMode] = useState<Mode>("view");
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [newDraft, setNewDraft] = useState<NewDraft>(EMPTY_NEW);
  const [notice, setNotice] = useState<Notice>(null);
  const [busy, setBusy] = useState(false);
  const adminKey = useSyncExternalStore(subscribeAdminKey, loadAdminKey, () => "");
  const [keyInput, setKeyInput] = useState("");

  const showList = useCallback((found: RunbookEntry[], keepId?: string) => {
    setListError("");
    setCards(found);
    const kept = keepId && found.find((c) => c.id === keepId);
    if (kept) setSelected(kept); // 목록 밖(LIST_LIMIT 장 넘음)이면 지금 보고 있는 카드를 그대로 둔다
  }, []);

  const showListError = useCallback((e: unknown) => {
    setCards([]);
    setListError(errorText(e));
  }, []);

  async function refresh(keepId?: string) {
    try {
      showList(await listCards(service, q), keepId);
    } catch (e) {
      showListError(e);
    }
  }

  useEffect(() => {
    // 처음 한 번만 자동으로 불러온다. 그 뒤 검색은 "찾기" 버튼으로 한다
    listCards().then(showList, showListError);
  }, [showList, showListError]);

  /** 수정 중이거나 추가 중인 글이 있으면, 버리기 전에 물어본다. 버려도 되면 true */
  function mayDiscard() {
    const before = selected ? toDraft(selected) : EMPTY_DRAFT;
    const dirty =
      (mode === "edit" && EDITABLE.some((f) => draft[f] !== before[f])) ||
      (mode === "new" && (Object.keys(EMPTY_NEW) as (keyof NewDraft)[]).some((k) => newDraft[k].trim() !== ""));
    return !dirty || window.confirm("쓰던 내용이 저장되지 않았어요. 버리고 넘어갈까요?");
  }

  async function pick(card: RunbookEntry) {
    if (card.id === selected?.id && mode === "edit") return; // 고치고 있는 카드를 다시 누르면 그대로 둔다
    if (!mayDiscard()) return;
    setMode("view");
    setNotice(null);
    setSelected(card);
    try {
      setSelected(await getCard(card.id)); // 목록을 불러온 뒤 다른 사람이 고쳤을 수 있어 새로 받는다
    } catch (e) {
      setNotice({ tone: "error", text: errorText(e) });
    }
  }

  function needKey() {
    if (adminKey) return false;
    setNotice({ tone: "error", text: "수정·삭제·추가는 관리 키가 있어야 해요. 위에서 관리 키를 먼저 넣어 주세요." });
    return true;
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setNotice(null);
    try {
      await action();
    } catch (e) {
      setNotice({ tone: "error", text: errorText(e) });
      if (e instanceof RunbookError && e.status === 401) {
        saveAdminKey("");
      }
    } finally {
      setBusy(false);
    }
  }

  function startEdit() {
    if (!selected || needKey()) return;
    setDraft(toDraft(selected));
    setMode("edit");
  }

  function saveEdit() {
    if (!selected) return;
    if (!draft.cause.trim()) {
      setNotice({ tone: "error", text: "원인은 비워 둘 수 없어요." });
      return;
    }
    const before = toDraft(selected);
    const changed = Object.fromEntries(EDITABLE.filter((f) => draft[f] !== before[f]).map((f) => [f, draft[f]]));
    if (Object.keys(changed).length === 0) {
      setMode("view");
      return;
    }
    run(async () => {
      const saved = await updateCard(selected.id, changed, adminKey);
      setSelected(saved);
      setMode("view");
      setNotice({ tone: "ok", text: "카드를 고쳤어요." });
      await refresh(saved.id);
    });
  }

  function remove() {
    if (!selected || needKey()) return;
    const ok = window.confirm(
      `이 카드를 지울까요?\n\n${selected.cause ?? selected.id}\n\n카드만 지워지고 조사 기록은 남아요. 지운 카드는 되돌릴 수 없어요.`,
    );
    if (!ok) return;
    run(async () => {
      await deleteCard(selected.id, adminKey);
      setSelected(null);
      setNotice({ tone: "ok", text: "카드를 지웠어요." });
      await refresh();
    });
  }

  function startNew() {
    if (needKey() || mode === "new") return; // 이미 추가 화면이면 쓰던 내용을 그대로 둔다
    if (!mayDiscard()) return;
    setSelected(null);
    setNewDraft(EMPTY_NEW);
    setMode("new");
  }

  function saveNew() {
    if (!newDraft.service.trim() || !newDraft.cause.trim()) {
      setNotice({ tone: "error", text: "원인 프로그램과 원인은 꼭 넣어 주세요." });
      return;
    }
    const card: NewCard = { service: newDraft.service.trim(), rule: newDraft.rule.trim() };
    if (newDraft.signature.trim()) card.signature = newDraft.signature.trim();
    for (const f of EDITABLE) if (newDraft[f].trim()) card[f] = newDraft[f].trim();
    run(async () => {
      const saved = await createCard(card, adminKey);
      setSelected(saved);
      setMode("view");
      setNotice({ tone: "ok", text: "카드를 추가했어요." });
      await refresh(saved.id);
    });
  }

  function applyKey() {
    const key = keyInput.trim();
    saveAdminKey(key);
    setKeyInput("");
    setNotice(key ? { tone: "ok", text: "관리 키를 넣었어요. 이 탭을 닫으면 지워져요." } : null);
  }

  return (
    <div>
      <h1 className="text-3xl font-bold">RunBook 카드</h1>
      <p className="mt-3 text-sm text-slate-600">
        사람이 승인한 조사에서 뽑아 둔 장애 유형 카드예요. 같은 장애가 다시 오면 서비스 AI 가 이 카드를 찾아 참고해요.
      </p>

      <AdminKeyBar
        hasKey={Boolean(adminKey)}
        value={keyInput}
        onChange={setKeyInput}
        onApply={applyKey}
        onClear={() => saveAdminKey("")}
      />

      {notice && (
        <p
          role="status"
          className={`mt-4 rounded-md px-4 py-3 text-sm ${
            notice.tone === "ok" ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-700"
          }`}
        >
          {notice.text}
        </p>
      )}

      <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <Card>
          <form
            className="flex flex-wrap gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              refresh();
            }}
          >
            <input
              value={service}
              onChange={(e) => setService(e.target.value)}
              placeholder="원인 프로그램" title="예: payment"
              className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm"
            />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="검색어" title="예: Invalid token"
              className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm"
            />
            <Btn variant="outline" type="submit" className="px-4">
              찾기
            </Btn>
          </form>

          <div className="mt-4 space-y-3">
            {cards === null && <p className="py-6 text-center text-sm text-slate-500">불러오는 중…</p>}
            {listError && <p className="py-6 text-center text-sm text-red-700">{listError}</p>}
            {cards?.length === 0 && !listError && (
              <p className="py-6 text-center text-sm text-slate-500">카드가 없어요.</p>
            )}
            {cards?.map((c) => (
              <button
                key={c.id}
                onClick={() => pick(c)}
                className={`block w-full rounded-md border p-4 text-left text-sm transition-colors ${
                  selected?.id === c.id ? "border-slate-900" : "border-slate-300 hover:border-slate-500"
                }`}
              >
                <div className="flex items-center gap-2">
                  <b>{c.service}</b>
                  <span className="truncate rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-600">
                    {c.signature || "(오류 문구 없음)"}
                  </span>
                  <span className="ml-auto shrink-0 text-xs text-slate-500">{hitsText(c)}</span>
                </div>
                <p className="mt-2 line-clamp-2 text-slate-700">
                  <span className="mr-2 text-slate-500">원인</span>
                  {shown(c, c.cause) || "-"}
                </p>
                <p className="line-clamp-1 text-slate-700">
                  <span className="mr-2 text-slate-500">조치</span>
                  {shown(c, c.resolution) || "-"}
                </p>
                <p className="mt-1 text-xs text-slate-500">마지막 발생 {when(c.last_seen)}</p>
              </button>
            ))}
            {cards?.length === LIST_LIMIT && (
              <p className="text-xs text-slate-500">
                서버가 한 번에 {LIST_LIMIT}장까지만 돌려줘요. 더 있으면 원인 프로그램이나 검색어로 좁혀 주세요.
              </p>
            )}
          </div>

          <Btn variant="outline" onClick={startNew} disabled={busy} className="mt-4 w-full">
            + 카드 직접 추가
          </Btn>
        </Card>

        <div>
          {mode === "new" ? (
            <NewCardForm
              draft={newDraft}
              onChange={setNewDraft}
              onSave={saveNew}
              onCancel={() => setMode("view")}
              busy={busy}
            />
          ) : selected ? (
            <CardDetail
              card={selected}
              editing={mode === "edit"}
              draft={draft}
              onDraft={setDraft}
              onEdit={startEdit}
              onSave={saveEdit}
              onCancel={() => setMode("view")}
              onDelete={remove}
              busy={busy}
            />
          ) : (
            <Card>
              <p className="py-10 text-center text-sm text-slate-500">왼쪽에서 카드를 고르면 자세히 보여요.</p>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}

function AdminKeyBar({
  hasKey,
  value,
  onChange,
  onApply,
  onClear,
}: {
  hasKey: boolean;
  value: string;
  onChange: (v: string) => void;
  onApply: () => void;
  onClear: () => void;
}) {
  if (hasKey) {
    return (
      <div className="mt-4 flex items-center gap-3 rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-sm">
        <span className="text-slate-700">관리 키를 넣었어요. 수정·삭제·추가를 할 수 있어요.</span>
        <button onClick={onClear} className="ml-auto text-slate-500 underline underline-offset-2 hover:text-slate-900">
          키 지우기
        </button>
      </div>
    );
  }
  return (
    <form
      className="mt-4 flex flex-wrap items-center gap-2 rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-sm"
      onSubmit={(e) => {
        e.preventDefault();
        onApply();
      }}
    >
      <span className="text-slate-700">수정·삭제·추가는 관리 키가 있어야 해요.</span>
      <input
        type="password"
        autoComplete="off"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="관리 키"
        className="ml-auto w-56 rounded-md border border-slate-300 px-3 py-1.5"
      />
      <Btn variant="outline" type="submit" className="px-4 py-1.5">
        넣기
      </Btn>
    </form>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="mt-5">
      <p className="text-xs font-bold text-slate-600">{label}</p>
      <div className="mt-1 text-sm">{children}</div>
    </div>
  );
}

function TextBox({
  value,
  onChange,
  placeholder,
  rows = 2,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  rows?: number;
}) {
  return (
    <textarea
      value={value}
      rows={rows}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm leading-6"
    />
  );
}

function CardDetail({
  card,
  editing,
  draft,
  onDraft,
  onEdit,
  onSave,
  onCancel,
  onDelete,
  busy,
}: {
  card: RunbookEntry;
  editing: boolean;
  draft: Draft;
  onDraft: (d: Draft) => void;
  onEdit: () => void;
  onSave: () => void;
  onCancel: () => void;
  onDelete: () => void;
  busy: boolean;
}) {
  return (
    <Card>
      <div className="flex items-start gap-3">
        <div className="min-w-0">
          <h2 className="text-xl font-bold">{card.service}</h2>
          <p className="mt-1 text-sm text-slate-600">
            경보 {card.rule || "-"} · {hitsText(card)} · 마지막 발생 {when(card.last_seen)}
          </p>
        </div>
        {!editing && (
          <div className="ml-auto flex shrink-0 gap-2">
            <Btn variant="outline" onClick={onEdit} disabled={busy} className="px-4 py-2">
              수정
            </Btn>
            <Btn variant="outline" onClick={onDelete} disabled={busy} className="px-4 py-2 text-red-700">
              삭제
            </Btn>
          </div>
        )}
      </div>

      <Field label="대표 오류 문구">
        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs">{card.signature || "-"}</span>
      </Field>

      {EDITABLE.map((f) => (
        <Field key={f} label={FIELD_LABEL[f]}>
          {editing ? (
            <TextBox
              value={draft[f]}
              onChange={(v) => onDraft({ ...draft, [f]: v })}
              placeholder={FIELD_HINT[f]}
              rows={f === "how_to_check" ? 3 : 2}
            />
          ) : (
            <p className="whitespace-pre-wrap leading-6">{shown(card, card[f]) || <span className="text-slate-400">-</span>}</p>
          )}
        </Field>
      ))}

      {editing && (
        <div className="mt-6 flex gap-3 border-t border-slate-200 pt-5">
          <Btn onClick={onSave} disabled={busy}>
            {busy ? "저장 중…" : "저장"}
          </Btn>
          <Btn variant="outline" onClick={onCancel} disabled={busy}>
            취소
          </Btn>
          <p className="self-center text-xs text-slate-500">원인 프로그램, 오류 문구, 승인 횟수는 바꿀 수 없어요.</p>
        </div>
      )}

      <div className="mt-6 border-t border-slate-200 pt-4 text-xs text-slate-500">
        <p>
          {sourceText(card.source)} · 처음 만든 때 {when(card.created_at)}
        </p>
        <p className="mt-1 font-mono">{card.id}</p>
      </div>
    </Card>
  );
}

function NewCardForm({
  draft,
  onChange,
  onSave,
  onCancel,
  busy,
}: {
  draft: NewDraft;
  onChange: (d: NewDraft) => void;
  onSave: () => void;
  onCancel: () => void;
  busy: boolean;
}) {
  const set = (k: keyof NewDraft) => (v: string) => onChange({ ...draft, [k]: v });
  return (
    <Card>
      <h2 className="text-xl font-bold">카드 직접 추가</h2>
      <p className="mt-1 text-sm text-slate-600">
        사람이 아는 장애 유형을 카드로 넣어요. 원인 프로그램, 경보 규칙, 대표 오류 문구가 같은 카드가 이미 있으면 추가되지 않아요.
      </p>

      <div className="grid gap-x-4 sm:grid-cols-2">
        <Field label="원인 프로그램 (필수)">
          <input
            value={draft.service}
            onChange={(e) => set("service")(e.target.value)}
            placeholder="예: payment"
            className="w-full rounded-md border border-slate-300 px-3 py-2"
          />
        </Field>
        <Field label="경보 규칙">
          <input
            list="runbook-rules"
            value={draft.rule}
            onChange={(e) => set("rule")(e.target.value)}
            placeholder="예: span_error_ratio"
            className="w-full rounded-md border border-slate-300 px-3 py-2"
          />
          <datalist id="runbook-rules">
            {RULES.map((r) => (
              <option key={r} value={r} />
            ))}
          </datalist>
        </Field>
      </div>
      <Field label="대표 오류 문구">
        <input
          value={draft.signature}
          onChange={(e) => set("signature")(e.target.value)}
          placeholder="예: Invalid token (비우면 원인의 따옴표 안 문구를 써요)"
          className="w-full rounded-md border border-slate-300 px-3 py-2"
        />
      </Field>
      {EDITABLE.map((f) => (
        <Field key={f} label={f === "cause" ? `${FIELD_LABEL[f]} (필수)` : FIELD_LABEL[f]}>
          <TextBox value={draft[f]} onChange={set(f)} placeholder={FIELD_HINT[f]} rows={f === "how_to_check" ? 3 : 2} />
        </Field>
      ))}

      <div className="mt-6 flex gap-3 border-t border-slate-200 pt-5">
        <Btn onClick={onSave} disabled={busy}>
          {busy ? "추가 중…" : "추가"}
        </Btn>
        <Btn variant="outline" onClick={onCancel} disabled={busy}>
          취소
        </Btn>
      </div>
    </Card>
  );
}
