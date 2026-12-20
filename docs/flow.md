# 전체 흐름: 알아채기부터 복구까지

노란색이 B(wood) 몫(감시 프로그램, 알람 프록시, 서비스 담당 AI), 회색·보라는 팀 뼈대(router, commander 등)입니다.

```mermaid
flowchart LR
    W["감시 프로그램<br/>Prometheus 30초"]:::mine --> P
    G["Grafana 경보<br/>웹훅 (선택)"] --> P
    M["수동 버튼<br/>대시보드"] --> P
    P["알람 프록시<br/>중복 막기·묶기<br/>모양 맞추기"]:::mine -- "POST /investigate" --> R[router]
    R --> S["agent(service)"]:::mine
    R --> D["agent(dependency)"]
    R --> I["agent(infra)"]
    R --> E[extra_check]
    S --> C[commander]:::lead
    D --> C
    I --> C
    E --> C
    C --> RT["retry<br/>최대 2번"]
    RT --> C
    C --> A["ask → wait"]
    C --> U[원인 불확실]
    A --> RC[recover]:::ok
    A --> MN[manual]

    classDef mine fill:#7a4a00,stroke:#f0a020,color:#ffe7b0
    classDef lead fill:#3b2d8f,stroke:#8b7cf0,color:#fff
    classDef ok fill:#2f5a12,stroke:#7cc040,color:#fff
```

| 칸 | 담당 | 파일 |
|---|---|---|
| 감시 프로그램 | B | `agent/watcher.py` |
| 알람 프록시 | B | `agent/alert_proxy.py` (작업 중) |
| agent(service) | B | `agent/agents/service.py`, `agent/prompts/service.md` |
| agent(dependency) | C | `agent/agents/dependency.py` |
| agent(infra) | D | `agent/agents/infra.py` |
| router, extra_check, commander, retry, ask, wait, recover, manual | A | `agent/graph.py` |

- 알람 프록시는 규칙으로만 판단합니다(판정 AI 없음). 같은 서비스·규칙은 10분에 한 번, 60초 안에 여러 서비스가 울리면 가장 먼저 울린 서비스 하나로 조사를 시작합니다.
- `/investigate` 로 보내는 알림은 팀 약속(docs/events.md) 다섯 칸 그대로입니다.
