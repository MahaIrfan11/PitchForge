from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .db import count_runs, get_engine, get_run, list_runs, save_run
from .llm import default_client
from .models import BatchRequest, LeadRun, QualifyRequest, VerdictLabel
from .pipeline import qualify, run_pipeline

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_engine()  # create tables
    yield


app = FastAPI(
    title="PitchForge",
    version="0.1.0",
    description="Task 1 — qualify a company as a PR lead.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, object]:
    settings = get_settings()
    llm = default_client()
    return {
        "status": "ok",
        "llm": llm.name if llm.name != "heuristic" else "heuristic (offline)",
        "google_news": settings.enable_google_news,
        "max_articles_for_maybe": settings.max_articles_for_maybe,
    }


@app.post("/qualify", response_model=LeadRun)
async def qualify_endpoint(request: QualifyRequest) -> LeadRun:
    """Task 1 only: is this company worth pitching?"""
    run = await qualify(str(request.url), max_pages=request.max_pages)
    save_run(run)
    return run


@app.post("/pipeline", response_model=LeadRun)
async def pipeline_endpoint(request: QualifyRequest) -> LeadRun:
    """Task 1 + Task 2: qualify, then find a timely hook if it's worth pitching."""
    run = await run_pipeline(str(request.url), max_pages=request.max_pages)
    save_run(run)
    return run


@app.post("/pipeline/batch", response_model=list[LeadRun])
async def batch_endpoint(request: BatchRequest) -> list[LeadRun]:
    """Run several URLs one after another and return them ranked.

    Sequential, not concurrent — news providers rate limit per IP.
    """
    runs = []
    for url in request.urls:
        run = await run_pipeline(str(url), max_pages=request.max_pages)
        save_run(run)
        runs.append(run)
    return sorted(runs, key=_rank_key, reverse=True)


def _rank_key(run: LeadRun) -> tuple:
    verdict = run.qualification
    label_rank = {"PITCH": 3, "MAYBE": 2, "SKIP": 1, "LOW_DATA": 0}
    return (
        label_rank.get(verdict.label.value, 0) if verdict else 0,
        1 if (run.pitch and run.pitch.survived) else 0,
        len(run.hooks),
        verdict.scores.story_signals if verdict and verdict.scores else 0,
        -(verdict.scores.articles_found if verdict and verdict.scores else 0),
    )


@app.get("/runs", response_model=list[LeadRun])
def runs_endpoint(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    label: VerdictLabel | None = None,
) -> list[LeadRun]:
    return list_runs(limit=limit, offset=offset, label=label.value if label else None)


@app.get("/runs/count")
def runs_count_endpoint(label: VerdictLabel | None = None) -> dict[str, int]:
    """Total matching runs, for paginating the history view. Declared before
    /runs/{run_id} below so "count" is never mistaken for a run id."""
    return {"total": count_runs(label=label.value if label else None)}


@app.get("/runs/{run_id}", response_model=LeadRun)
def run_endpoint(run_id: str) -> LeadRun:
    run = get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"no run with id {run_id}")
    return run
