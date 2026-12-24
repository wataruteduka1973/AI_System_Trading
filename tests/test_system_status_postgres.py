"""`build_system_status` on a real PostgreSQL: every query runs against the real schema, and the
outbox, halt and bot counts come out right. Opt-in like the other postgres tests: needs an EMPTY
dedicated worker_test_* database, and leaves it empty."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from app.models.audit import OutboxEvent, SystemEvent
from app.models.strategy import TradingHalt
from app.models.workspace import Workspace
from app.monitoring.system_status import build_system_status

import postgres_support

pytestmark = postgres_support.marks


@pytest.fixture(scope="module")
def sessions():
    yield from postgres_support.scratch_sessions()


def _status(db, workspace_id, now):
    return build_system_status(
        db,
        workspace_id,
        now=now,
        trading_stale_after=timedelta(seconds=180),
        market_data_overdue_after=timedelta(seconds=600),
    )


def test_an_empty_workspace_is_idle_and_has_nothing_to_report(sessions) -> None:
    with sessions() as db:
        workspace = Workspace(name="empty")
        db.add(workspace)
        db.commit()

        result = _status(db, workspace.id, datetime.now(UTC))

    assert result.overall == "ok" and result.problems == []
    assert (result.trading_worker.status, result.market_data_worker.status) == ("idle", "idle")
    assert result.bots == {} and result.halts == {} and result.connections == []
    assert result.notifications.pending_events == 0


def test_halts_and_the_workspaces_own_outbox_are_counted_and_nobody_elses(sessions) -> None:
    now = datetime.now(UTC)
    with sessions() as db:
        mine, other = Workspace(name="mine"), Workspace(name="other")
        db.add_all([mine, other])
        db.flush()

        def event(workspace, status, age_minutes):
            correlation = uuid4()
            db.add(
                SystemEvent(
                    workspace_id=workspace.id,
                    severity="error",
                    category="system",
                    event_type="bot_failed",
                    source_type="test",
                    correlation_id=correlation,
                    message="m",
                    payload={},
                )
            )
            db.add(
                OutboxEvent(
                    aggregate_type="t",
                    aggregate_id=uuid4(),
                    event_type="bot_failed",
                    payload={},
                    correlation_id=correlation,
                    status=status,
                    created_at=now - timedelta(minutes=age_minutes),
                )
            )

        event(mine, "pending", 12)
        event(mine, "pending", 2)
        event(mine, "failed", 60)
        event(mine, "published", 90)
        event(other, "pending", 600)  # another workspace's backlog is not this one's
        for level, ws in (("entry_halted", mine), ("emergency_stopped", mine), ("warning", other)):
            db.add(
                TradingHalt(
                    workspace_id=ws.id,
                    scope_type="workspace",
                    level=level,
                    reason_code=f"r-{level}",
                    status="active",
                )
            )
        db.commit()

        result = _status(db, mine.id, now)

    assert result.notifications.pending_events == 2
    assert 700 <= result.notifications.oldest_pending_age_seconds <= 760  # the 12-minute one
    assert result.notifications.failed_events_last_7_days == 1
    assert result.halts == {"entry_halted": 1, "emergency_stopped": 1}
    assert result.overall == "attention"
    assert any("緊急停止中" in p for p in result.problems)
    assert any("通知が2件、5分以上配信されていません" in p for p in result.problems)
    assert any("届けられなかった通知が、直近7日に1件" in p for p in result.problems)
