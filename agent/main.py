from fastapi import FastAPI

app = FastAPI(title="Incident Agent API")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
