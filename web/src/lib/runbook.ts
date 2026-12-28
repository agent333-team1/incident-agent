// RunBook 카드 관리 (이슈 #49). 보고서 서버(용우님)의 RunBook API 를 부른다.
// 브라우저는 /reports-api/* 로 부르고 Next.js 가 보고서 서버로 넘겨준다 (next.config.ts).
//
// 관리 키: 수정·삭제·추가는 X-Admin-Key 헤더가 있어야 한다. 키는 코드에 넣지 않고,
// 사람이 화면에서 입력한 값을 이 탭의 sessionStorage 에만 둔다 (탭을 닫으면 지워진다).

const BASE = "/reports-api/runbook";
const KEY_STORAGE = "runbook-admin-key";

/** 서버가 한 번에 돌려주는 최대 카드 수 (archive.py 의 limit 상한) */
export const LIST_LIMIT = 100;

/** 사람이 고칠 수 있는 칸 (archive.py 의 EDITABLE) */
export const EDITABLE = ["symptom", "cause", "confusable", "how_to_check", "resolution"] as const;
export type EditableField = (typeof EDITABLE)[number];

export const FIELD_LABEL: Record<EditableField, string> = {
  symptom: "증상",
  cause: "원인",
  confusable: "헷갈리는 곳",
  how_to_check: "확인 방법",
  resolution: "조치",
};

export type RunbookEntry = {
  id: string;
  sig: string;
  service: string;
  rule: string;
  signature: string; // 대표 오류 문구 (정규화된 것)
  symptom: string | null;
  cause: string | null;
  confusable: string | null;
  how_to_check: string | null;
  resolution: string | null;
  source: string; // seed, manual, 또는 처음 만든 조사 번호
  created_at: string;
  last_seen: string;
  hits: number; // 같은 유형이 승인된 횟수
};

export type NewCard = { service: string; rule: string; signature?: string } & Partial<Record<EditableField, string>>;

/** 서버가 오류로 답했을 때. status 로 화면 안내를 고른다 */
export class RunbookError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

const STATUS_TEXT: Record<number, string> = {
  401: "관리 키가 맞지 않아요. 키를 다시 확인해 주세요.",
  403: "보고서 서버에서 RunBook 쓰기가 꺼져 있어요 (서버에 관리 키가 설정되지 않음).",
  404: "없는 카드예요. 다른 사람이 이미 지웠을 수 있어요. 목록을 새로 고쳐 주세요.",
  409: "같은 유형의 카드가 이미 있어요.",
  422: "꼭 넣어야 하는 칸이 비었거나, 고칠 수 없는 칸이에요.",
};

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { cache: "no-store", ...init });
  } catch {
    throw new RunbookError(0, "보고서 서버에 연결하지 못했어요.");
  }
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { detail?: unknown } | null;
    const detail = typeof body?.detail === "string" ? body.detail : "";
    const text = STATUS_TEXT[res.status] ?? `보고서 서버가 오류로 답했어요 (HTTP ${res.status}).`;
    throw new RunbookError(res.status, res.status === 409 && detail ? `${text} (${detail})` : text);
  }
  return (await res.json()) as T;
}

function adminHeaders(key: string): HeadersInit {
  return { "Content-Type": "application/json", "X-Admin-Key": key };
}

/** 카드 찾기. service 와 q(검색어)가 비면 승인 횟수가 많은 순으로 최대 LIST_LIMIT 장 */
export async function listCards(service = "", q = ""): Promise<RunbookEntry[]> {
  const params = new URLSearchParams({ service: service.trim(), q: q.trim(), limit: String(LIST_LIMIT) });
  const data = await call<{ cards: RunbookEntry[] }>(`?${params}`);
  return data.cards;
}

export function getCard(id: string): Promise<RunbookEntry> {
  return call<RunbookEntry>(`/${encodeURIComponent(id)}`);
}

export function updateCard(id: string, fields: Partial<Record<EditableField, string>>, key: string) {
  return call<RunbookEntry>(`/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: adminHeaders(key),
    body: JSON.stringify(fields),
  });
}

export function deleteCard(id: string, key: string) {
  return call<{ deleted: string }>(`/${encodeURIComponent(id)}`, { method: "DELETE", headers: adminHeaders(key) });
}

export function createCard(card: NewCard, key: string) {
  return call<RunbookEntry>("", { method: "POST", headers: adminHeaders(key), body: JSON.stringify(card) });
}

// 관리 키 저장소. useSyncExternalStore(subscribeAdminKey, loadAdminKey, () => "") 로 읽는다.
let memoryKey = ""; // sessionStorage 가 막힌 브라우저에서는 이 화면에 있는 동안만 쓴다
const listeners = new Set<() => void>();

export function loadAdminKey(): string {
  try {
    return sessionStorage.getItem(KEY_STORAGE) ?? "";
  } catch {
    return memoryKey;
  }
}

export function saveAdminKey(key: string) {
  memoryKey = key;
  try {
    if (key) sessionStorage.setItem(KEY_STORAGE, key);
    else sessionStorage.removeItem(KEY_STORAGE);
  } catch {
    // memoryKey 로 대신한다
  }
  listeners.forEach((notify) => notify());
}

export function subscribeAdminKey(notify: () => void) {
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
  };
}
