"""조사 결과 저장과 읽기. 저장 모양은 에이전트 서버 GET /runs/{run_id} 응답 그대로다.

eval/runs/<시나리오>/<저장 시각>-<run_id>.json
  {"scenario": ..., "saved_at": ..., "run_id": ..., "finished": bool, "events": [...]}
"""

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import schemas as s
from eval.grader import events_from_dicts

RUNS_DIR = Path(__file__).resolve().parent / "runs"


def fetch(api_url: str, run_id: str, timeout: float = 10) -> dict:
    with urllib.request.urlopen(f"{api_url.rstrip('/')}/runs/{run_id}", timeout=timeout) as r:
        return json.load(r)


def save(snapshot: dict, scenario: str, folder: Path = RUNS_DIR) -> Path:
    now = datetime.now(timezone.utc)
    out = folder / scenario / f"{now:%Y%m%dT%H%M%SZ}-{snapshot['run_id']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    body = {"scenario": scenario, "saved_at": now.isoformat(), **snapshot}
    out.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def load_all(folder: Path = RUNS_DIR) -> list[tuple[str, list[s.Event], Path]]:
    """(시나리오, 이벤트, 파일) 목록. 끝나지 않은 조사도 그대로 읽는다 (채점에서 걸러진다)."""
    out = []
    for path in sorted(folder.glob("*/*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        out.append((data["scenario"], events_from_dicts(data["events"]), path))
    return out
