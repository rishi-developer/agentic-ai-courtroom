"""Shared fixtures for the reliability tests.

``isolated_db`` points every module that uses the application session
factory, and the LangGraph checkpointer, at temporary SQLite files, so these
tests never read or modify the real courtroom.db / courtroom_checkpoints.db.
The fixtures are opt-in: existing tests are unaffected.
"""
import sys

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.main  # noqa: F401  (imports every module that uses the DB)
from app.core.metrics import metrics
from app.database import connection
from app.database.base import Base
from app.models import Case, Evidence, Suspect, Trial, Witness


@pytest_asyncio.fixture(loop_scope="session")
async def isolated_db(tmp_path, monkeypatch):
    engine = connection.build_engine(f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )

    original = connection.AsyncSessionLocal
    for name, module in list(sys.modules.items()):
        if name.startswith("app") and getattr(module, "AsyncSessionLocal", None) is original:
            monkeypatch.setattr(module, "AsyncSessionLocal", session_factory)

    monkeypatch.setattr(
        "app.graph.checkpointer.CHECKPOINT_DATABASE",
        str(tmp_path / "checkpoints.db"),
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with session_factory() as db:
        case = Case(title="Test Case", description="A test case.", case_type="Theft")
        db.add(case)
        await db.flush()
        db.add_all([
            Suspect(case_id=case.id, name="Alex", role="accused", description="Suspect"),
            Evidence(
                case_id=case.id, evidence_code="E001", title="CCTV",
                description="Footage", evidence_type="CCTV", content="Footage content",
            ),
            Witness(
                case_id=case.id, name="Sarah", role="manager",
                knowledge_profile="Knows the office", original_statement="I left at 6",
            ),
        ])
        await db.commit()

    metrics.reset()

    yield session_factory

    # Safety net: the isolation must still be in place at the end of a test.
    from app.graph import checkpointer as checkpointer_module
    assert str(tmp_path) in checkpointer_module.CHECKPOINT_DATABASE, \
        "test reverted the checkpoint DB isolation"
    assert connection.AsyncSessionLocal is session_factory, \
        "test reverted the application DB isolation"

    await engine.dispose()


@pytest_asyncio.fixture(loop_scope="session")
async def client(isolated_db):
    transport = httpx.ASGITransport(app=app.main.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http


@pytest.fixture
def make_trial(isolated_db):
    async def _make(status="pending"):
        async with isolated_db() as db:
            case_id = (await db.execute(select(Case.id))).scalars().first()
            trial = Trial(case_id=case_id, status=status)
            db.add(trial)
            await db.commit()
            await db.refresh(trial)
            return trial.id
    return _make


@pytest.fixture
def get_trial(isolated_db):
    async def _get(trial_id):
        async with isolated_db() as db:
            return await db.get(Trial, trial_id)
    return _get
