/** 누가 시작한 조사인지. 감시 프로그램이면 "자동 감지", 사람이 장애 버튼 등으로 시작했으면 "버튼 클릭" */
export function TriggerTag({ source }: { source: string }) {
  const manual = source === "manual";
  return (
    <span
      title={manual ? "사람이 버튼을 눌러 시작한 조사" : "감시 프로그램이 이상을 발견해 저절로 시작한 조사"}
      className={`inline-flex items-center whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
        manual ? "border-violet-200 bg-violet-50 text-violet-700" : "border-sky-200 bg-sky-50 text-sky-700"
      }`}
    >
      {manual ? "버튼 클릭" : "자동 감지"}
    </span>
  );
}
