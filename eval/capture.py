"""백데이터 뽑기: 장애를 실제로 켰다 끄면서 그 시간대의 지표·로그·트레이스·알림을 파일로 남긴다.

사용 (저장소 루트에서):
  FLAG_CMD='ssh <팀 서버> bash setflag.sh {name} {variant}' \\
  PROMETHEUS_URL=... JAEGER_URL=... OPENSEARCH_URL=... ALERT_PROXY_URL=... \\
    python eval/capture.py payment-failure [켜 둘 분, 기본 10]

순서
  1. 평소 상태 BASE_MIN(기본 2)분 기다림 (켜기 전 구간도 같이 저장하려고)
  2. 정답지(eval/answers/<시나리오>.json)의 flag 를 on 으로 켬. 시각 기록
  3. 켠 채로 정한 시간만큼 둠. 그동안 알람 프록시에 사건이 생기면 기록
  4. 장애가 켜진 채로 트레이스를 내려받음 (Jaeger 는 오래된 트레이스를 지운다)
  5. 무슨 일이 있어도 끔 (finally). 끈 시각 기록
  6. 복구를 기다림: 정답지의 culprit 과 traps 서비스 에러율이 기준(5%) 아래로 2번 연속 내려오면 복구 (최대 RECOVER_MIN 분)
  7. 켜기 전부터 복구까지의 지표와 로그를 내려받음

결과: eval/backdata/<시나리오>/<켠 시각 UTC>/ 아래
  answer.json   정답지 + 켠·끈·복구 시각, 기대 근거
  metrics.json  서비스별 초당 요청·에러율·p95 (30초 간격, Prometheus 스팬 지표, 감시 프로그램과 같은 식)
  logs.json     에러·경고 로그 원문 (OpenSearch)
  traces.json   에러 트레이스 원문 (Jaeger, 정답지에 나온 서비스마다)
  alert.json    알람 프록시가 만든 사건 (알림 다섯 칸)
  capture.json  뽑은 조건과 건수

공유 서버의 장애 플래그를 켜는 스크립트라 돌리기 전에 서버 주인에게 확인받는다.
"""

import gzip
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LIMIT_ERR = 0.05
LIMIT_P95 = 1500
STEP = 30


def now() -> datetime:
    return datetime.now(UTC)


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def get_json(url: str, body: dict | None = None, timeout: float = 30) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read())


def set_flag(cmd: str, name: str, variant: str) -> None:
    subprocess.run(shlex.split(cmd.format(name=name, variant=variant)), check=True)


# ---- Prometheus: 감시 프로그램(watcher.py)과 같은 식 ----
KIND = 'span_kind=~"SPAN_KIND_SERVER|SPAN_KIND_CONSUMER"'
QUERIES = {
    "rps": f"sum by (service_name) (rate(traces_span_metrics_calls_total{{{KIND}}}[2m]))",
    "errors_rps": f'sum by (service_name) (rate(traces_span_metrics_calls_total{{{KIND},status_code="STATUS_CODE_ERROR"}}[2m]))',
    "p95_ms": f"histogram_quantile(0.95, sum by (service_name, le) (rate(traces_span_metrics_duration_milliseconds_bucket{{{KIND}}}[2m])))",
}


def prom_range(base: str, query: str, start: datetime, end: datetime) -> dict[str, list[list]]:
    q = urllib.parse.urlencode({"query": query, "start": start.timestamp(), "end": end.timestamp(), "step": STEP})
    out = {}
    for r in get_json(f"{base.rstrip('/')}/api/v1/query_range?{q}")["data"]["result"]:
        out[r["metric"].get("service_name", "")] = [[int(float(t)), float(v)] for t, v in r["values"]]
    return out


def metrics(base: str, start: datetime, end: datetime) -> dict:
    raw = {k: prom_range(base, q, start, end) for k, q in QUERIES.items()}
    services = sorted(set().union(*raw.values()) - {""})
    series = {}
    for svc in services:
        rows = {}
        for k in QUERIES:
            for t, v in raw[k].get(svc, []):
                rows.setdefault(t, {})[k] = v
        out = []
        for t in sorted(rows):
            r = rows[t]
            rps = r.get("rps")
            err = (r.get("errors_rps", 0.0) / rps) if rps else None
            p95 = r.get("p95_ms")
            out.append({"t": iso(datetime.fromtimestamp(t, UTC)), "rps": rps, "error_ratio": err,
                        "p95_ms": None if p95 is None or p95 != p95 else p95})
        series[svc] = out
    return {"source": "prometheus", "step_seconds": STEP, "window": "2m", "queries": QUERIES, "services": series}


# ---- OpenSearch: 에러·경고 로그 원문 ----
def logs(base: str, start: datetime, end: datetime, size: int = 1000) -> dict:
    index = os.getenv("OPENSEARCH_INDEX", "otel-logs-*")
    body = {"size": size, "sort": [{"@timestamp": "asc"}],
            "query": {"bool": {"filter": [
                {"range": {"@timestamp": {"gte": iso(start), "lte": iso(end)}}},
                # 에이전트 도구(tools/opensearch.py)와 같은 칸: severity.number 13 이상 = WARN·ERROR·FATAL
                {"bool": {"should": [{"range": {"severity.number": {"gte": 13}}},
                                     {"match": {"severity.text": "error"}}, {"match": {"severity.text": "warn"}}],
                          "minimum_should_match": 1}}]}}}
    res = get_json(f"{base.rstrip('/')}/{urllib.parse.quote(index, safe='*,-_.')}/_search", body)
    hits = res.get("hits", {})
    total = hits.get("total", {})
    return {"source": "opensearch", "index": index, "total": total.get("value") if isinstance(total, dict) else total,
            "returned": len(hits.get("hits", [])), "hits": [{"_index": h.get("_index"), "_id": h.get("_id"), **h.get("_source", {})}
                                                           for h in hits.get("hits", [])]}


# ---- Jaeger: 트레이스 원문 (서버가 v3 API 라서 OTLP 모양으로 받는다) ----
def _get_or_empty(url: str) -> dict:
    try:
        return get_json(url, timeout=90)
    except urllib.error.HTTPError as error:
        if error.code == 404:  # "No traces found"
            return {}
        raise


def trace_summary(spans: list[dict]) -> dict:
    """한 트레이스의 요약: 에러 스팬, 가장 긴 스팬, 걸린 시간."""
    start = min(int(s["startTimeUnixNano"]) for s in spans)
    end = max(int(s["endTimeUnixNano"]) for s in spans)
    errs = [s for s in spans if (s.get("status") or {}).get("code") in (2, "STATUS_CODE_ERROR")]
    return {"duration_ms": (end - start) / 1e6, "spans": len(spans),
            "error_spans": [{"service": s["_service"], "name": s.get("name"), "message": (s.get("status") or {}).get("message", "")}
                            for s in errs]}


def traces(base: str, services: list[str], start: datetime, end: datetime, depth: int = 60, keep: int = 15) -> dict:
    """서비스마다 최근 트레이스 depth 개를 받아 에러가 있는 것 keep 개와 가장 느린 것 keep 개를 남긴다."""
    out = {}
    for svc in services:
        q = urllib.parse.urlencode({"query.service_name": svc, "query.start_time_min": iso(start), "query.start_time_max": iso(end),
                                    "query.search_depth": depth})
        try:
            res = _get_or_empty(f"{base.rstrip('/')}/api/v3/traces?{q}")
        except Exception as error:  # 한 서비스가 실패해도 나머지는 남긴다
            out[svc] = {"error": f"{type(error).__name__}: {error}"}
            continue
        by_id: dict[str, list[dict]] = {}
        for rs in (res.get("result") or {}).get("resourceSpans", []):
            name = next((a["value"].get("stringValue") for a in rs.get("resource", {}).get("attributes", []) if a["key"] == "service.name"), "")
            for ss in rs.get("scopeSpans", []):
                for sp in ss.get("spans", []):
                    by_id.setdefault(sp["traceId"], []).append({**sp, "_service": name})
        items = [{"trace_id": tid, **trace_summary(sp), "spans_raw": sp} for tid, sp in by_id.items()]
        errors = [x for x in items if x["error_spans"]][:keep]
        slow = sorted(items, key=lambda x: -x["duration_ms"])[:keep]
        out[svc] = {"searched": len(items), "with_error": len([x for x in items if x["error_spans"]]),
                    "error_traces": errors, "slowest_traces": slow}
    return {"source": "jaeger", "api": "v3", "search_depth": depth, "services": out}


def incidents_since(proxy: str, since: datetime) -> list[dict]:
    try:
        found = get_json(f"{proxy.rstrip('/')}/incidents")
    except Exception:
        return []
    return [i for i in found if i.get("started", "") >= iso(since)[:19]]


def fault_on(fault: dict) -> None:
    if fault["kind"] == "none":  # 장애 없는 평소 상태 (거짓 경보 확인용)
        return
    if fault["kind"] == "flag":
        set_flag(os.environ["FLAG_CMD"], fault["name"], fault["on"])
    elif fault["kind"] == "scale":
        subprocess.run(shlex.split(os.environ["SCALE_CMD"].format(ns=fault["namespace"], name=fault["deployment"], n=fault["to"])), check=True)
    else:
        raise ValueError(f"모르는 장애 종류: {fault['kind']}")


def fault_off(fault: dict) -> None:
    if fault["kind"] == "none":
        return
    if fault["kind"] == "flag":
        set_flag(os.environ["FLAG_CMD"], fault["name"], fault["off"])
    else:
        subprocess.run(shlex.split(os.environ["SCALE_CMD"].format(ns=fault["namespace"], name=fault["deployment"], n=fault["back"])), check=True)


def health_now(base: str, services: list[str]) -> dict[str, dict]:
    """서비스마다 지금 에러율과 p95 (감시 프로그램 기준과 같은 식)."""
    out = {}
    for key, query in (("error_ratio", f'({QUERIES["errors_rps"]})/({QUERIES["rps"]})'), ("p95_ms", QUERIES["p95_ms"])):
        q = urllib.parse.urlencode({"query": query})
        found = {r["metric"].get("service_name"): float(r["value"][1]) for r in get_json(f"{base.rstrip('/')}/api/v1/query?{q}")["data"]["result"]}
        for svc in services:
            v = found.get(svc)
            out.setdefault(svc, {})[key] = None if v is None or v != v else round(v, 4)
    return out


def healthy(h: dict[str, dict]) -> bool:
    return all((v.get("error_ratio") or 0) < LIMIT_ERR and (v.get("p95_ms") or 0) < LIMIT_P95 for v in h.values())


BIG = {"logs.json", "metrics.json", "traces.json"}  # 이 셋은 .json.gz 로 저장


def main(argv: list[str]) -> int:
    scenario = argv[1]
    on_min = float(argv[2]) if len(argv) > 2 else 10
    base_min = float(os.getenv("BASE_MIN", "2"))
    recover_min = float(os.getenv("RECOVER_MIN", "10"))
    answer = json.loads((ROOT / "answers" / f"{scenario}.json").read_text(encoding="utf-8"))
    fault = answer.get("fault") or {"kind": "flag", **answer["flag"]}
    prom, jaeger, osearch = os.environ["PROMETHEUS_URL"], os.environ["JAEGER_URL"], os.environ["OPENSEARCH_URL"]
    proxy = os.getenv("ALERT_PROXY_URL", "")
    watch = answer.get("watch") or [answer["culprit"], *answer.get("traps", [])]

    t_begin = now()
    print(f"평소 상태 {base_min}분 기록 {health_now(prom, watch)}", flush=True)
    time.sleep(base_min * 60)
    t_on = t_off = None
    found: list[dict] = []
    tr: dict = {}
    peak: dict[str, dict] = {}
    stopped_early = False
    try:
        fault_on(fault)
        t_on = now()
        print(f"{iso(t_on)} 장애 켬 {fault}. {on_min}분 둠", flush=True)
        until = t_on + timedelta(minutes=on_min)
        guard = os.getenv("GUARD_CMD")  # 선택. 준비 안 된 파드 수를 출력하는 명령. 켜기 전보다 늘면 바로 끈다 (부하 장애 안전장치)
        guard_base = int(subprocess.run(shlex.split(guard), capture_output=True, text=True).stdout.strip() or 0) if guard else 0
        while now() < until:
            time.sleep(30)
            if guard:
                bad = int(subprocess.run(shlex.split(guard), capture_output=True, text=True).stdout.strip() or 0)
                if bad > guard_base:
                    print(f"{iso(now())} 준비 안 된 파드가 {guard_base} → {bad}개로 늘어 바로 멈춤", flush=True)
                    stopped_early = True
                    break
            h = health_now(prom, watch)
            for svc, v in h.items():
                for k, x in v.items():
                    if x is not None and x > (peak.setdefault(svc, {}).get(k) or 0):
                        peak[svc][k] = x
            print(f"{iso(now())} {h}", flush=True)
            if proxy and not found:
                found = incidents_since(proxy, t_on)
                if found:
                    print(f"{iso(now())} 알람 프록시 사건 생김: {found[0].get('alert', {})}", flush=True)
        print("장애가 켜진 채로 트레이스 내려받기", flush=True)
        tr = traces(jaeger, watch, t_on, now())
    finally:
        fault_off(fault)
        t_off = now()
        print(f"{iso(t_off)} 장애 끔", flush=True)

    t_rec, ok = None, 0
    deadline = t_off + timedelta(minutes=recover_min)
    while now() < deadline:
        time.sleep(30)
        h = health_now(prom, watch)
        ok = ok + 1 if healthy(h) else 0
        print(f"{iso(now())} 복구 확인 {h} ({ok}/2)", flush=True)
        if ok >= 2:
            t_rec = now()
            break
    t_end = now()

    folder = ROOT / "backdata" / scenario / t_on.strftime("%Y%m%dT%H%M%SZ")
    folder.mkdir(parents=True, exist_ok=True)
    lg = logs(osearch, t_on - timedelta(minutes=1), t_off + timedelta(minutes=2))
    incidents = found or (incidents_since(proxy, t_on) if proxy else [])
    files = {
        "answer.json": {**answer, "fault": fault, "fault_on_at": iso(t_on), "fault_off_at": iso(t_off),
                        "recovered_at": iso(t_rec) if t_rec else None, "peak_while_on": peak,
                        "watcher_fired": bool(incidents), "stopped_early_by_guard": stopped_early},
        "metrics.json": metrics(prom, t_begin, t_end),
        "logs.json": lg,
        "traces.json": tr,
        "alert.json": {"source": "alert-proxy", "incidents": incidents},
    }
    counts = {"log_hits": lg["returned"], "log_total": lg["total"],
              "traces": {k: ({"searched": v.get("searched"), "with_error": v.get("with_error")} if "searched" in v else v)
                         for k, v in tr.get("services", {}).items()},
              "incidents": len(incidents)}
    files["capture.json"] = {"scenario": scenario, "began_at": iso(t_begin), "ended_at": iso(t_end),
                             "on_minutes": on_min, "base_minutes": base_min, "recovered": t_rec is not None, "counts": counts}
    for name, data in files.items():
        text = json.dumps(data, ensure_ascii=False, indent=1)
        if name in BIG:  # 큰 파일은 gzip 으로 (17묶음 106MB → 6MB). 읽는 쪽은 tools/replay.py read_json
            (folder / f"{name}.gz").write_bytes(gzip.compress(text.encode("utf-8"), 9, mtime=0))
        else:
            (folder / name).write_text(text, encoding="utf-8")
    print(f"저장: {folder}\n{json.dumps(counts, ensure_ascii=False)}", flush=True)
    return 0 if t_rec else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
