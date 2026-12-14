// startAt/resultAt/doneAt 은 데모 재생용 시각(tick 단위, 1 tick ≈ 0.9초)
export type Viz =
  | { kind: "deploy"; at: string; label: string }
  | { kind: "ratio"; parts: { label: string; pct: number }[] }
  | { kind: "gauge"; label: string; value: number; warn: number }
  | { kind: "log"; lines: string[] }
  | { kind: "spark"; points: number[]; label: string };

export type Step = {
  viz: Viz;
  thought: string;
  tool: string;
  result: string;
  startAt: number;
  resultAt: number;
};

export type Agent = {
  key: "App" | "DB" | "Infra";
  name: string;
  steps: Step[];
  summary: string;
  doneAt: number;
};

export const AGENTS: Agent[] = [
  {
    key: "App",
    name: "App 담당",
    steps: [
      {
        thought: "비슷한 과거 장애에 배포 오류가 있어 직전 배포부터 본다",
        tool: 'get_deploys(service="주문 API", start, end)',
        viz: { kind: "deploy", at: "02:08", label: "v2.4.1 배포" },
        result: "02:08 v2.4.1 배포",
        startAt: 2,
        resultAt: 3,
      },
      {
        thought: "에러 내용을 본다",
        tool: 'get_errors(service="주문 API", start, end)',
        viz: { kind: "ratio", parts: [{ label: "DB 쓰기 실패", pct: 92 }, { label: "기타", pct: 8 }] },
        result: '대부분 "DB 쓰기 실패"',
        startAt: 4,
        resultAt: 5,
      },
    ],
    summary: "배포는 있었지만 에러는 DB 쓰기 쪽",
    doneAt: 6,
  },
  {
    key: "DB",
    name: "DB 담당",
    steps: [
      {
        thought: "비슷한 과거 장애의 원인이 디스크여서 디스크부터 본다",
        tool: 'get_metrics(host="db-1", metric="disk", start, end)',
        viz: { kind: "gauge", label: "db-1 디스크", value: 99.8, warn: 90 },
        result: "02:10 디스크 99.8%",
        startAt: 2,
        resultAt: 4,
      },
      {
        thought: "쓰기가 실제로 막혔는지 본다",
        tool: 'get_db_logs(host="db-1", start, end)',
        viz: { kind: "log", lines: ["02:10:12 ERROR No space left on device", "02:10:12 ERROR write failed: orders", "02:10:13 ERROR write failed: orders"] },
        result: '02:10부터 "공간 부족" 오류',
        startAt: 5,
        resultAt: 6,
      },
    ],
    summary: "디스크가 차서 쓰기가 막힘",
    doneAt: 7,
  },
  {
    key: "Infra",
    name: "Infra 담당",
    steps: [
      {
        thought: "서버 CPU·메모리를 본다",
        tool: 'get_metrics(host="app-*", metric="cpu", start, end)',
        viz: { kind: "spark", label: "app 서버 CPU", points: [32, 35, 31, 38, 34, 36, 33, 37, 35, 34] },
        result: "정상 범위",
        startAt: 2,
        resultAt: 3,
      },
      {
        thought: "결제 API가 느려졌는지 본다",
        tool: 'get_external_latency(api="결제", start, end)',
        viz: { kind: "spark", label: "결제 API 응답 시간", points: [210, 220, 205, 230, 215, 225, 212, 218, 222, 216] },
        result: "응답 시간 평소 범위",
        startAt: 4,
        resultAt: 7,
      },
    ],
    summary: "서버와 외부 결제 API 모두 정상 범위",
    doneAt: 8,
  },
];

export type Extra = {
  id: string;
  title: string;
  desc: string;
  tool: string;
  result: string;
  /** 기본으로 켜져 있는 항목의 재생 시각 */
  preset?: { startAt: number; resultAt: number };
};

export const EXTRAS: Extra[] = [
  {
    id: "traffic",
    title: "트래픽 급증",
    desc: "요청량 · 봇 · 이벤트",
    tool: 'get_traffic(service="주문 API", start, end)',
    result: "요청량 평소 범위",
    preset: { startAt: 3, resultAt: 5 },
  },
  {
    id: "config",
    title: "설정 변경",
    desc: "기능 플래그 · 환경변수",
    tool: 'get_config_changes(service="주문 API", start, end)',
    result: "변경 기록 없음",
    preset: { startAt: 4, resultAt: 7 },
  },
  {
    id: "cert",
    title: "인증서 · 키 만료",
    desc: "SSL · API 키 · 도메인",
    tool: "get_cert_expiry(domain, start, end)",
    result: "만료 임박 항목 없음",
  },
  {
    id: "external",
    title: "외부 서비스 장애",
    desc: "클라우드 · CDN 상태",
    tool: "get_external_status(provider, start, end)",
    result: "장애 공지 없음",
  },
  {
    id: "data",
    title: "데이터 이상",
    desc: "특정 데이터만 실패",
    tool: 'get_failed_records(service="주문 API", start, end)',
    result: "특정 데이터 편중 없음",
  },
  {
    id: "security",
    title: "보안 이상",
    desc: "이상 접속 · 키 유출",
    tool: "get_security_events(start, end)",
    result: "이상 징후 없음",
  },
];

export const PAST_INCIDENTS = [
  {
    title: "주문 DB 디스크 가득 참",
    when: "[예시 날짜]",
    symptom: "주문 API 5xx 급증, DB 쓰기 실패",
    cause: "db-1 디스크 가득 참",
    fix: "오래된 로그 정리",
    applied: "DB 담당이 디스크부터 확인",
  },
  {
    title: "배포 직후 결제 화면 오류",
    when: "[예시 날짜]",
    symptom: "배포 5분 뒤 5xx 급증",
    cause: "배포한 코드의 오류",
    fix: "배포 롤백",
    applied: "App 담당이 직전 배포부터 확인",
  },
];

export const ROUTER = {
  input: "주문 API 5xx 급증 (prometheus · HTTP 5xx 비율 > 5% · 02:13)",
  similar: "비슷한 과거 장애 2건 참고",
  thought:
    "5xx 비율이 기준을 넘었고 주문 경로라 사용자 영향이 크다. 원인이 코드, DB, 서버 중 어디인지 아직 모르므로 세 담당에게 모두 보낸다.",
  severity: "P1",
  route: "조사 시작",
  agents: ["App 담당", "DB 담당", "Infra 담당"],
  scope: {
    time: "01:43 ~ 02:13 (알림 30분 전부터)",
    targets: "주문 API 서버 · db-1 · 결제 API 연결",
  },
  rule: "P1·P2는 항상 세 담당 모두 조사 (코드로 고정). 담당을 줄이는 판단은 P3·P4에서만 한다.",
  doneAt: 1,
};

export const END_TICK = 8;

// ---- 상황판 (원인 후보 의심도 + 에이전트 대화) ----
export type Speaker = "Router" | "App" | "DB" | "Infra" | "지휘관";

export const SECONDS_PER_TICK = 7;

export const HYPOTHESES = [
  {
    name: "02:08 배포 v2.4.1",
    tag: "App",
    pts: [[0, 40], [3, 60], [5, 22], [8, 3]],
    excludedAt: 8,
  },
  {
    name: "db-1 디스크 부족",
    tag: "DB",
    pts: [[0, 20], [4, 78], [6, 95]],
  },
  {
    name: "결제 API 지연",
    tag: "Infra",
    pts: [[0, 15], [3, 10], [7, 3]],
    excludedAt: 7,
  },
  {
    name: "트래픽 급증",
    tag: "추가 확인",
    pts: [[0, 15], [5, 4]],
    excludedAt: 5,
  },
  {
    name: "설정 변경",
    tag: "추가 확인",
    pts: [[0, 10], [7, 3]],
    excludedAt: 7,
  },
] as { name: string; tag: string; pts: number[][]; excludedAt?: number }[];

export const FEED: { at: number; from: Speaker; text: string }[] = [
  { at: 1, from: "Router", text: "P1로 분류했어요. 세 담당 모두 01:43~02:13 범위로 조사해 주세요." },
  { at: 3, from: "App", text: "02:08에 v2.4.1 배포가 있었어요. 일단 가장 수상해요." },
  { at: 4, from: "DB", text: "잠깐, db-1 디스크가 99.8%예요. 02:10부터 올라 있어요." },
  { at: 5, from: "App", text: "에러를 보니 대부분 “DB 쓰기 실패”예요. 코드 쪽은 아닌 것 같아요." },
  { at: 5, from: "지휘관", text: "트래픽은 평소 수준이네요. 후보에서 뺍니다." },
  { at: 6, from: "DB", text: "로그에 “공간 부족” 오류 확인했어요. 쓰기가 막힌 게 맞습니다." },
  { at: 7, from: "Infra", text: "서버 CPU도 결제 API 응답도 평소 범위예요. 제 쪽 원인은 아니에요." },
  { at: 7, from: "지휘관", text: "설정 변경 기록도 없습니다." },
  { at: 8, from: "지휘관", text: "근거가 모였어요. 원인은 db-1 디스크로 정리하고, 배포는 제외할게요." },
];
