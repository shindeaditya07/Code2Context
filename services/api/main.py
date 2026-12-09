"""API entry point. Phase 1.1 stub: liveness only."""

from fastapi import FastAPI

app = FastAPI(title="LegacyLens API", version="0.1.0")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Liveness. Never touches the database (AGENTS.md 4.3)."""
    return {"status": "ok"}
