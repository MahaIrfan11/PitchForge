"""Run persistence.

Every run is stored whole as JSON alongside a few queryable columns. Tasks 2
and 3 add hook and pitch payloads to the same envelope, so keeping the blob
intact avoids a migration per stage. The extracted columns exist so the ranked
lead list is a single indexed query rather than a full-table JSON scan.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Iterable

from sqlalchemy import Engine, func
from sqlmodel import Field, Session, SQLModel, create_engine, desc, select

from .config import get_settings
from .models import LeadRun

log = logging.getLogger(__name__)


class RunRecord(SQLModel, table=True):
    __tablename__ = "runs"

    id: str = Field(primary_key=True)
    url: str = Field(index=True)
    domain: str = Field(default="", index=True)
    company_name: str = Field(default="")
    status: str = Field(default="pending", index=True)
    label: str | None = Field(default=None, index=True)
    # Ranking columns: best leads are PITCH, with the most story signals and
    # the least existing coverage.
    label_rank: int = Field(default=0, index=True)
    pitch_ready: int = Field(default=0, index=True)  # 1 when a pitch survived the critic
    hook_count: int = Field(default=0, index=True)
    story_signals: int = Field(default=0, index=True)
    articles_found: int = Field(default=0, index=True)
    created_at: datetime
    duration_ms: int | None = None
    payload: str = ""


_engine: Engine | None = None


def _add_missing_columns(engine: Engine) -> None:
    """`create_all` creates missing tables but never alters existing ones, so a new
    RunRecord column needs adding here by hand (no migration tool on purpose)."""
    if not engine.url.get_backend_name().startswith("sqlite"):
        return

    with engine.begin() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(runs)").fetchall()
        if not rows:
            return  # table doesn't exist yet; create_all will make it
        existing = {row[1] for row in rows}

        for column in RunRecord.__table__.columns:
            if column.name in existing:
                continue
            sql_type = column.type.compile(engine.dialect)
            default = "0" if "INT" in sql_type.upper() or "FLOAT" in sql_type.upper() else "''"
            conn.exec_driver_sql(
                f"ALTER TABLE runs ADD COLUMN {column.name} {sql_type} DEFAULT {default}"
            )
            log.info("added missing column runs.%s", column.name)


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        url = get_settings().database_url
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        _engine = create_engine(url, connect_args=connect_args)
        SQLModel.metadata.create_all(_engine)
        _add_missing_columns(_engine)
    return _engine


def reset_engine() -> None:
    """Tests point PITCHFORGE_DATABASE_URL at a temp file, then call this."""
    global _engine
    _engine = None


LABEL_RANK = {"PITCH": 3, "MAYBE": 2, "SKIP": 1, "LOW_DATA": 0}


def save_run(run: LeadRun) -> None:
    verdict = run.qualification
    scores = verdict.scores if verdict else None
    record = RunRecord(
        id=run.id,
        url=run.url,
        domain=verdict.profile.domain if verdict and verdict.profile else "",
        company_name=verdict.profile.name if verdict and verdict.profile else "",
        status=run.status.value,
        label=verdict.label.value if verdict else None,
        label_rank=LABEL_RANK.get(verdict.label.value, 0) if verdict else 0,
        pitch_ready=1 if (run.pitch and run.pitch.survived) else 0,
        hook_count=len(run.hooks),
        story_signals=scores.story_signals if scores else 0,
        articles_found=scores.articles_found if scores else 0,
        created_at=run.created_at,
        duration_ms=run.duration_ms,
        payload=run.model_dump_json(),
    )
    with Session(get_engine()) as session:
        session.merge(record)
        session.commit()


def get_run(run_id: str) -> LeadRun | None:
    with Session(get_engine()) as session:
        record = session.get(RunRecord, run_id)
        if record is None:
            return None
        return LeadRun.model_validate(json.loads(record.payload))


def list_runs(
    *, limit: int = 50, offset: int = 0, label: str | None = None
) -> list[LeadRun]:
    statement = select(RunRecord)
    if label:
        statement = statement.where(RunRecord.label == label)
    statement = (
        statement.order_by(
            desc(RunRecord.label_rank),
            desc(RunRecord.pitch_ready),
            desc(RunRecord.hook_count),
            desc(RunRecord.story_signals),
            RunRecord.articles_found,
            desc(RunRecord.created_at),
        )
        .limit(limit)
        .offset(offset)
    )
    with Session(get_engine()) as session:
        rows: Iterable[RunRecord] = session.exec(statement).all()
        return [LeadRun.model_validate(json.loads(r.payload)) for r in rows]


def count_runs(*, label: str | None = None) -> int:
    """Total matching rows, ignoring limit/offset — the frontend needs this to
    know how many pages of history exist."""
    statement = select(func.count()).select_from(RunRecord)
    if label:
        statement = statement.where(RunRecord.label == label)
    with Session(get_engine()) as session:
        return session.exec(statement).one()
