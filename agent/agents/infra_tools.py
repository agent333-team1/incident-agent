"""인프라 담당 AI 의 조회 도구. 읽기 전용이고 tools/prometheus.py 와 tools/kubernetes.py 를 감싼다.

- get_pod_status: 프로그램별 실행 중인 파드 개수와 재시작 횟수가 언제 바뀌었는지 (Prometheus).
                  쿠버네티스 접속 정보가 있으면 마지막 종료 이유(OOMKilled 등)도 함께 본다.
- get_pod_events: 쿠버네티스 이벤트. 접속 정보(KUBERNETES_URL)가 있을 때만 AI 에게 보여 준다.
- get_metrics:    파드나 노드의 CPU·메모리 추세와 한도 (Prometheus).

[왜 감싸는가] AI 가 지표 이름이나 PromQL, 파드 이름 뒤의 임의 글자(payment-84c9548bd4-v59hq)를 몰라도
  프로그램 이름(payment)만으로 부를 수 있게 한다. 요약도 숫자와 단위를 사람이 읽는 모양으로 바꾼다.

[지표 이름] 2026-12-22 팀 장비의 Prometheus 에서 있는 것을 확인했다.
  파드 CPU·메모리: container_* (cAdvisor), 파드 개수·재시작: k8s_* (k8s_cluster 수집기), 노드: system_* (hostmetrics)
"""

import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import schemas as s
from agents.toolbox import ToolArgError, default_step, when
from tools import common, kubernetes, prometheus

MAX_PODS = 10  # 이름 없이 파드 자원을 볼 때 한도에 가까운 것부터 이만큼
LIVE_WINDOW = timedelta(minutes=15)  # 알림 뒤 이 시간 안에 조사하면 '지금'까지 본다
SAFE = "bcdfghjklmnpqrstvwxz2456789"  # 쿠버네티스가 파드 이름 뒤에 붙이는 임의 글자에 쓰는 문자
MI = 1024 * 1024


def now() -> datetime:
    return datetime.now(UTC)


def pod_pattern(name: str) -> str:
    """프로그램 이름이나 파드 이름에 맞는 정규식. frontend 는 frontend-proxy 의 파드와 맞지 않는다."""
    return f"{name.replace('.', '[.]')}((-[{SAFE}]+){{1,2}}|-[0-9]+)?"


def hms(at: datetime | str) -> str:
    return (common.parse_time(at) if isinstance(at, str) else common.to_utc(at)).strftime("%H:%M:%S")


def points(record: s.Record) -> list[tuple[str, float]]:
    return [(at, value) for at, value, _ in record.raw["points"] if value is not None]


def with_finish_time(record: s.Record, start: datetime, end: datetime) -> s.Record:
    """파드 상태 요약의 '마지막 종료' 에 종료 시각과 조사 구간 안팎을 붙인다.
    예: r 마지막 종료 OOMKilled(exit 137, 12:31:20 UTC 종료 · 조사 구간 안)
    지금 종료된 상태가 OOMKilled 면 "지금" 이라고 따로 적는다. 재시작을 반복하는 파드는 마지막 종료가 Error 이고
    OOMKilled 는 현재 상태 쪽에만 보이기도 한다 (run-014)."""
    parts = []
    for c in record.raw.get("containers") or []:
        last = c.get("last_terminated")
        if last:
            at = last.get("finished_at")
            when = ""
            if at:
                t = common.parse_time(at)
                where = "조사 구간 안" if start <= t <= end else "조사 구간 전" if t < start else "조사 구간 뒤"
                when = f", {hms(t)} UTC 종료 · {where}"
            parts.append(f"{c.get('name')} 마지막 종료 {last.get('reason') or 'unknown'}(exit {last.get('exit_code')}{when})")
        if c.get("state") in ("waiting", "terminated") and c.get("state_reason"):
            now = " (지금 메모리 한도를 넘어 종료된 상태)" if c["state_reason"] == "OOMKilled" else ""
            parts.append(f"{c.get('name')} 현재 {c['state']} {c['state_reason']}{now}")
    raw = record.raw
    summary = f"{raw.get('pod')}: {raw.get('phase')}, 재시작 {raw.get('restart_count')}회" + ("; " + "; ".join(parts) if parts else "")
    return record.model_copy(update={"summary": common.clean_text(summary, 400)})


def changed_at(values: list[tuple[str, float]]) -> str | None:
    """마지막 값으로 바뀐 시각. 구간 내내 같으면 None."""
    for (_, before), (at, _) in zip(reversed(values[:-1]), reversed(values)):
        if before != values[-1][1]:
            return at
    return None


@dataclass(frozen=True)
class Resource:
    query: str
    limit_query: str | None
    unit: str
    scale: float = 1


class InfraTools:
    """AI 가 부르는 도구 묶음. fetchers 로 실제 서버 대신 녹화나 가짜 응답을 끼울 수 있다 (키: prometheus, kubernetes)."""

    def __init__(self, namespace: str, *, fetchers: Mapping[str, Callable] | None = None,
                 clock: Callable[[], datetime] = now):
        kubernetes.check_names(namespace, None)
        self.namespace = namespace
        self.fetchers = dict(fetchers or {})
        self.clock = clock
        self.has_kubernetes = "kubernetes" in self.fetchers or bool(os.getenv("KUBERNETES_URL", "").strip())

    # ---- AI 에게 보여 주는 설명 ----

    def specs(self) -> list[dict[str, Any]]:
        time = "시간대가 있는 ISO 시각 (예: 2026-12-18T22:15:00Z). 생략하면 조사 범위"
        span = {"start": {"type": "string", "description": f"시작 {time}"}, "end": {"type": "string", "description": f"끝 {time}"}}
        name = {"type": "string", "description": "프로그램 이름 (예: payment). 생략하면 전체"}
        tools = [
            ("get_pod_status", "프로그램별 실행 중인 파드 개수와 재시작 횟수가 언제 어떻게 바뀌었는지 본다. "
             "꺼진 프로그램(파드 0개)과 재시작한 프로그램을 찾는다", {"name": name, **span}, []),
            ("get_metrics", "파드 또는 노드의 CPU·메모리 추세와 한도를 본다", {
                "target": {"type": "string", "enum": ["pod", "node"]}, "metric": {"type": "string", "enum": ["cpu", "memory"]},
                "name": {**name, "description": "프로그램 이름. pod 일 때만 쓰고, 생략하면 한도에 가까운 파드와 알림이 온 서비스의 파드"}, **span,
            }, ["target", "metric"]),
        ]
        if self.has_kubernetes:
            tools.append(("get_pod_events", "쿠버네티스 이벤트(스케줄 실패, 이미지 받기 실패, 재시작 대기, 파드 개수 변경)를 본다. "
                          "보통 1시간쯤 뒤 사라진다", {"name": name, **span}, []))
        return [{"name": n, "description": d, "parameters": {"type": "object", "properties": p, "required": r}}
                for n, d, p, r in tools]

    def execute(self, tool: str, args: Any, scope: s.Scope) -> common.ToolOutput:
        """도구를 실행한다. 잘못된 호출은 ToolArgError, 서버 문제는 status="error" 인 결과다."""
        spec = next((t for t in self.specs() if t["name"] == tool), None)
        if spec is None:
            raise ToolArgError(f"없는 도구입니다: {tool}")
        if not isinstance(args, dict):
            raise ToolArgError("인자는 JSON 객체여야 합니다")
        args = {k: v for k, v in args.items() if v is not None}
        params = spec["parameters"]
        if unknown := [k for k in args if k not in params["properties"]]:
            raise ToolArgError(f"{tool} 에 없는 인자입니다: {', '.join(unknown)}")
        if missing := [k for k in params["required"] if k not in args]:
            raise ToolArgError(f"{tool} 에 {', '.join(missing)} 가 필요합니다")
        for key, value in args.items():
            allowed = params["properties"][key].get("enum")
            if not isinstance(value, str) or (allowed and value not in allowed):
                raise ToolArgError(f"{tool} 의 {key} 는 {' 또는 '.join(allowed) if allowed else '글자'}여야 합니다")

        start, end = when(args, "start", scope.start), min(when(args, "end", self._end(scope)), self.clock())  # 아직 오지 않은 시각은 볼 수 없다
        name = args.get("name") or None
        try:
            if name:
                kubernetes.check_names(self.namespace, name)
            if tool == "get_metrics":
                return self.get_metrics(args["target"], args["metric"], name, start, end, scope.targets)
            return (self.get_pod_status if tool == "get_pod_status" else self.get_pod_events)(name, start, end)
        except ToolArgError:
            raise
        except ValueError as error:  # 이름 규칙, 시간 순서 등
            raise ToolArgError(str(error)) from None

    def _end(self, scope: s.Scope) -> datetime:
        """방금 난 장애면 알림 뒤에 드러난 변화도 보이도록 '지금'까지 본다. 지난 장애는 조사 범위 그대로다."""
        current = self.clock()
        return current if scope.end < current < scope.end + LIVE_WINDOW else scope.end

    def _range(self, query: str, start: datetime, end: datetime) -> common.ToolOutput:
        return prometheus.query_range(query, start, end, default_step(start, end), fetch=self.fetchers.get("prometheus"))

    # ---- 파드 개수와 재시작 ----

    def get_pod_status(self, name: str | None, start: datetime, end: datetime) -> common.ToolOutput:
        ns = f'k8s_namespace_name="{self.namespace}"'
        workload = f',k8s_deployment_name="{name}"' if name else ""
        pods = f',k8s_pod_name=~"{pod_pattern(name)}"' if name else ""
        available = self._range(f"max by (k8s_deployment_name) (k8s_deployment_available{{{ns}{workload}}})", start, end)
        if available.status == "error":
            return available
        desired = self._range(f"max by (k8s_deployment_name) (k8s_deployment_desired{{{ns}{workload}}})", start, end)
        restarts = self._range(
            f"max by (k8s_pod_name, k8s_container_name) (k8s_container_restarts{{{ns}{pods}}})", start, end)
        wanted = {r.raw["labels"].get("k8s_deployment_name"): r for r in desired.records}

        notable: list[s.Record] = []
        steady: list[str] = []
        for record in available.records:
            app = record.raw["labels"].get("k8s_deployment_name", "unknown")
            count, want = points(record), points(wanted[app]) if app in wanted else []
            if not count:
                continue
            made = self._count_record(app, record, count, want)
            if name or changed_at(count) or count[-1][1] == 0 or (want and count[-1][1] < want[-1][1]):
                notable.append(made)
            else:
                steady.append(app)
        for record in restarts.records:
            count = points(record)
            if count and count[-1][1] > count[0][1]:
                notable.append(self._restart_record(record, count))

        notes: list[str] = []
        if restarts.status == "error":
            notes.append("재시작 횟수는 조회하지 못했다")
        elif restarts.status == "empty":
            notes.append("재시작 횟수 기록이 없어 확인하지 못했다")
        elif not any("재시작" in r.summary for r in notable):
            notes.append("이 구간에 재시작 횟수가 늘어난 파드는 없다")
        notable += self._termination_records(name, notes, start, end)
        if steady:
            notable.append(self._steady_record(steady, available.records[0], start, end))
        if not notable:
            where = f"{name} 의 " if name else ""
            return common.ToolOutput(status="empty", summary=". ".join(
                [f"{where}파드 개수 기록이 없다. 정상이라는 뜻이 아니라 확인하지 못했다는 뜻이다 (이름을 확인할 것)", *notes]))
        notes.append(f"{hms(end)} UTC 까지 확인한 결과다. 그 뒤는 확인하지 못했다")
        summary = "; ".join(r.summary for r in notable[:4]) + (f" 외 {len(notable) - 4}건" if len(notable) > 4 else "")
        return common.ToolOutput(status="ok", summary=". ".join([summary, *notes]), records=notable)

    def _count_record(self, app: str, record: s.Record, count: list, want: list) -> s.Record:
        first, last, at = int(count[0][1]), int(count[-1][1]), changed_at(count)
        goal = f", 설정된 개수 {int(want[-1][1])}개" if want else ""
        if at:
            text = f"{app}: 실행 중인 파드 {first}개 → {last}개 ({hms(at)} UTC 부터{goal})"
        elif (low := min(v for _, v in count)) < last:
            text = f"{app}: 실행 중인 파드 {last}개, 한때 {int(low)}개까지 줄었음{goal}"
        else:
            text = f"{app}: 실행 중인 파드 {last}개, 구간 내내 같음{goal}"
        return record.model_copy(update={
            "at": common.parse_time(at) if at else record.at, "summary": text,
            "raw": {"deployment": app, "available_first": first, "available_last": last,
                    "desired_last": int(want[-1][1]) if want else None, "changed_at": at, "query": record.raw["query"],
                    "points": record.raw["points"]}})

    def _restart_record(self, record: s.Record, count: list) -> s.Record:
        pod, at = record.raw["labels"].get("k8s_pod_name", "unknown"), changed_at(count)
        text = f"{pod}: 이 구간에 재시작 {int(count[-1][1] - count[0][1])}회 (마지막 {hms(at)} UTC, 누적 {int(count[-1][1])}회)"
        return record.model_copy(update={"at": common.parse_time(at), "summary": text})

    def _steady_record(self, apps: list[str], sample: s.Record, start: datetime, end: datetime) -> s.Record:
        apps = sorted(apps)
        ident = prometheus.make_id("steady " + sample.raw["query"], {"apps": ",".join(apps)}, end, common.format_time(start))
        return s.Record(id=ident, source="prometheus", at=sample.at, raw={"deployments": apps, "query": sample.raw["query"]},
                        summary=f"프로그램 {len(apps)}개는 파드 개수가 그대로이고 모두 실행 중: {', '.join(apps)}")

    def _termination_records(self, name: str | None, notes: list[str], start: datetime, end: datetime) -> list[s.Record]:
        """쿠버네티스에서 본 종료 이유. 재시작했거나 정상이 아닌 파드만.
        종료 시각을 요약에 함께 적는다. 시각이 없으면 AI 가 "누적 재시작 중 예전 것일 수 있다"며 원인과 잇지 못한다."""
        if not self.has_kubernetes:
            notes.append("종료 이유(OOMKilled 등)는 쿠버네티스 접속 정보가 없어 확인하지 못했다")
            return []
        out = kubernetes.get_pod_status(self.namespace, fetch=self.fetchers.get("kubernetes"))
        if out.status == "error":
            notes.append(f"종료 이유는 확인하지 못했다: {out.summary}")
        pattern = re.compile(pod_pattern(name)) if name else None
        return [with_finish_time(r, start, end) for r in out.records if (not pattern or pattern.fullmatch(r.raw["pod"]))
                and (r.raw["restart_count"] or r.raw["phase"] not in ("Running", "Succeeded")
                     or any(c["state"] == "waiting" for c in r.raw["containers"]))]

    # ---- 이벤트 ----

    def get_pod_events(self, name: str | None, start: datetime, end: datetime) -> common.ToolOutput:
        out = kubernetes.get_events(self.namespace, start, end, fetch=self.fetchers.get("kubernetes"))
        if not name or out.status != "ok":
            return out
        pattern = re.compile(pod_pattern(name))  # 파드뿐 아니라 디플로이먼트 이벤트(파드 개수 변경)도 함께 본다
        found = [r for r in out.records if pattern.fullmatch(r.raw["object_name"])]
        if not found:
            return common.ToolOutput(status="empty", summary=(
                f"{name} 의 이벤트 0건. 조회는 됐지만 기록이 없다. 정상이라는 뜻이 아니라 확인하지 못했다는 뜻이다"))
        return common.ToolOutput(status="ok", records=found, summary=f"{name} 이벤트 {len(found)}건: "
                                 + "; ".join(r.summary for r in found[-3:]))

    # ---- CPU·메모리 ----

    def _resource(self, target: str, metric: str, name: str | None) -> Resource:
        if target == "node":
            if metric == "memory":
                return Resource('100 * sum by (host_name) (system_memory_usage_bytes{state="used"})'
                                " / sum by (host_name) (system_memory_usage_bytes)", None, "%")
            return Resource('100 * (1 - sum by (host_name) (rate(system_cpu_time_seconds_total{state="idle"}[2m]))'
                            " / sum by (host_name) (rate(system_cpu_time_seconds_total[2m])))", None, "%")
        sel = f'namespace="{self.namespace}",container!=""' + (f',pod=~"{pod_pattern(name)}"' if name else "")
        # 재시작하면 옛 컨테이너와 새 컨테이너가 잠깐 겹쳐 보여서, 컨테이너마다 하나만 남기고 더한다
        one = lambda m: f"max by (pod, container) ({m}{{{sel}}})"  # noqa: E731
        if metric == "memory":
            return Resource(f"sum by (pod) ({one('container_memory_working_set_bytes')})",
                            f"sum by (pod) ({one('container_spec_memory_limit_bytes')} > 0)", "Mi", 1 / MI)
        return Resource(f"sum by (pod) (rate(container_cpu_usage_seconds_total{{{sel}}}[2m]))",
                        f"sum by (pod) ({one('container_spec_cpu_quota')} / {one('container_spec_cpu_period')})", "m", 1000)

    def get_metrics(self, target: str, metric: str, name: str | None, start: datetime, end: datetime,
                    alerted: Sequence[str] = ()) -> common.ToolOutput:
        """이름 없이 파드를 보면 한도에 가까운 MAX_PODS 개와, 순위와 상관없이 알림이 온 서비스(alerted)의 파드를 돌려준다."""
        res = self._resource(target, metric, name)
        used = self._range(res.query, start, end)
        if used.status == "error":
            return used
        limits: dict[str, float] = {}
        if res.limit_query and used.records:
            for r in self._range(res.limit_query, start, end).records:
                if values := points(r):
                    limits[r.raw["labels"].get("pod", "")] = max(v for _, v in values) * res.scale

        rows: list[tuple[float, s.Record, list[float], str]] = []
        for record in used.records:
            values = [(at, v * res.scale) for at, v in points(record)]
            if not values:
                continue
            pod = record.raw["labels"].get("pod", "")
            label = f"{pod if target == 'pod' else '노드'} {'메모리' if metric == 'memory' else 'CPU'}"
            limit = 100.0 if target == "node" else limits.get(pod)
            peak_at, peak = max(values, key=lambda x: x[1])
            cap = "" if target == "node" else f", 한도 {limit:.0f}{res.unit}의 {100 * peak / limit:.0f}%" if limit else ", 한도 기록 없음"
            text = (f"{label}: {values[0][1]:.0f}{res.unit} → {values[-1][1]:.0f}{res.unit}, "
                    f"최고 {peak:.0f}{res.unit} ({hms(peak_at)} UTC{cap})")
            made = record.model_copy(update={"summary": text, "raw": {
                "target": target, "pod": pod or None, "metric": metric, "unit": res.unit, "limit": limit,
                "peak_at": peak_at, "query": record.raw["query"], "points": [[at, round(v, 2)] for at, v in values]}})
            rows.append((peak / limit if limit else 0, made, [round(v, 2) for _, v in values], label))
        if not rows:
            who = f"{name} 파드" if name else "파드" if target == "pod" else "노드"
            return common.ToolOutput(status="empty", summary=(
                f"{who}의 {metric} 지표가 없다. 정상이라는 뜻이 아니라 확인하지 못했다는 뜻이다 (이름과 시간 범위를 확인할 것)"))
        rows.sort(key=lambda x: x[0], reverse=True)
        shown = rows[:MAX_PODS]
        _, _, series, label = shown[0]
        chart = (s.GaugeChart(label=label, value=series[-1], warn=85) if target == "node"
                 else s.SparkChart(label=f"{label}({res.unit})", points=series))
        summary = "; ".join(r.summary for _, r, _, _ in shown[:3])
        if len(rows) > 3:
            summary += f" (파드 {len(rows)}개 중 한도에 가까운 순서로 {len(shown)}개를 가져옴)"
        records = [r for _, r, _, _ in shown]
        if target == "pod" and not name:
            for service in alerted:
                pattern = re.compile(pod_pattern(service))
                own = [r for _, r, _, _ in rows if pattern.fullmatch(r.raw["pod"] or "")]
                records += [r for r in own if r not in records]
                summary += f". 알림이 온 {service}: " + ("; ".join(r.summary for r in own) or f"{metric} 지표가 없어 확인하지 못했다")
        return common.ToolOutput(status="ok", summary=summary, records=records, chart=chart)
