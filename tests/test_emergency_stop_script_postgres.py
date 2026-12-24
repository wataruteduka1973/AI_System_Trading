"""`scripts/emergency_stop.py`, the stop for when the API is down, against a real PostgreSQL.
It must stop what was named and nothing else, say when it could not finish the job, and run
as a command."""

import importlib.util
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from app.models.market_data import Candle
from sqlalchemy import update

import postgres_support
from trading_world import World

pytestmark = postgres_support.marks

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "emergency_stop.py"
spec = importlib.util.spec_from_file_location("emergency_stop_script", SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


@pytest.fixture(scope="module")
def sessions():
    yield from postgres_support.scratch_sessions()


@pytest.fixture
def make_bought(sessions):
    """Running bots, each in its own workspace, holding the position bought at 110."""
    opened = []

    def make() -> World:
        db = sessions()
        opened.append(db)
        world = World(db)
        world.breakout()
        world.start()
        assert world.evaluate()["action"] == "opened"
        db.commit()  # nothing held open while the script writes
        return world

    yield make
    for db in opened:
        db.close()


@pytest.fixture
def run(sessions, monkeypatch, capsys):
    """Runs the script's `main` against the test database."""
    monkeypatch.setattr(script, "SessionLocal", sessions)

    def run_script(*args: object) -> tuple[int, str]:
        monkeypatch.setattr(sys, "argv", ["emergency_stop.py", *map(str, args)])
        code = script.main()
        return code, capsys.readouterr().out

    return run_script


def state(world: World) -> tuple[str, str, list[tuple[str, str]]]:
    """(bot state, position status, active halts as (scope, level)), read afresh."""
    world.db.expire_all()
    result = (
        world.bot.actual_state,
        world.position().status,
        [(halt.scope_type, halt.level) for halt in world.active_halts()],
    )
    world.db.commit()
    return result


RUNNING = ("running", "open", [])


def test_a_workspace_stop_leaves_positions_open_and_other_workspaces_alone(
    make_bought, run
) -> None:
    mine, other = make_bought(), make_bought()

    code, out = run("--workspace-id", mine.workspace_id)

    assert code == 0
    assert "[OK] emergency stop activated" in out and "(workspace)" in out
    assert "stopped bots: 1" in out and "closing orders" not in out
    assert state(mine) == ("stopped", "open", [("workspace", "emergency_stopped")])
    assert state(other) == RUNNING


def test_a_bot_stop_with_close_positions_sells_at_market_and_can_be_repeated(
    make_bought, run
) -> None:
    mine = make_bought()

    code, out = run(
        "--workspace-id",
        mine.workspace_id,
        "--bot-id",
        mine.bot.id,
        "--close-positions",
        "--reason",
        "drill",
    )

    assert code == 0
    assert "(bot)" in out and "closing orders: 1" in out and "[WARN]" not in out
    assert state(mine) == ("stopped", "closed", [("bot", "emergency_stopped")])
    assert mine.orders()[1] == ("sell", "emergency-close", Decimal(110))

    # Run again (a second operator, or unsure the first worked): no second sale.
    code, out = run(
        "--workspace-id", mine.workspace_id, "--bot-id", mine.bot.id, "--close-positions"
    )

    assert code == 0
    assert "already active" in out and "closing orders: 0" in out
    assert len(mine.orders()) == 2


def test_a_position_that_cannot_be_sold_is_reported_and_the_stop_still_holds(
    make_bought, run
) -> None:
    mine = make_bought()
    # No final candle, so there is no market price to sell at.
    mine.db.execute(
        update(Candle).where(Candle.instrument_id == mine.instrument.id).values(is_final=False)
    )
    mine.db.commit()

    code, out = run("--workspace-id", mine.workspace_id, "--close-positions")

    assert code == 1
    assert "closing orders: 0" in out and "not closed: market_price_unavailable" in out
    assert state(mine) == ("stopped", "open", [("workspace", "emergency_stopped")])


def test_a_bot_of_another_workspace_is_refused_and_nothing_stops(make_bought, run, capsys) -> None:
    mine, other = make_bought(), make_bought()

    with pytest.raises(SystemExit) as refused:
        run("--workspace-id", mine.workspace_id, "--bot-id", other.bot.id)

    assert refused.value.code == 2
    assert "bot not found in this workspace" in capsys.readouterr().err
    assert state(mine) == RUNNING
    assert state(other) == RUNNING


def test_it_runs_as_a_command(make_bought) -> None:
    """With the script's own database session, the way an operator runs it."""
    mine = make_bought()

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--workspace-id", str(mine.workspace_id)],
        env={**os.environ, "DATABASE_URL": postgres_support.TEST_URL},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "[OK] emergency stop activated" in result.stdout
    assert state(mine) == ("stopped", "open", [("workspace", "emergency_stopped")])


def test_a_mistyped_workspace_id_says_so_and_stops_nothing(make_bought, run, capsys) -> None:
    mine = make_bought()

    with pytest.raises(SystemExit) as refused:
        run("--workspace-id", uuid4())

    assert refused.value.code == 2
    assert "workspace not found; nothing was stopped" in capsys.readouterr().err
    assert state(mine) == RUNNING
