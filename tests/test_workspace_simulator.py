"""The workspace simulator, checked in memory: no Postgres needed."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

import pytest

from simulators.workspace.simulator import TABLES, WorkspaceSimulator, month_starts

END = date(2026, 12, 19)


def _run(seed: int = 7) -> tuple[WorkspaceSimulator, dict[str, list[tuple[Any, ...]]]]:
    simulator = WorkspaceSimulator(END, seed=seed)
    rows: dict[str, list[tuple[Any, ...]]] = {table: [] for table in TABLES}
    for batch in simulator.generate(months=24, workspaces=150):
        for table, new in batch.rows.items():
            rows[table].extend(new)
    return simulator, rows


@pytest.fixture(scope="module")
def generated() -> tuple[WorkspaceSimulator, dict[str, list[tuple[Any, ...]]]]:
    return _run()


def test_same_arguments_give_the_same_rows(generated) -> None:
    _, rows = generated
    assert _run()[1] == rows
    assert _run(seed=8)[1] != rows


def test_history_is_whole_calendar_months() -> None:
    starts = month_starts(END, 24)
    assert (starts[0], starts[-1], len(starts)) == (date(2025, 1, 1), date(2026, 12, 1), 24)


def test_nothing_happens_after_the_end_date_or_outside_membership(generated) -> None:
    _, rows = generated
    assert all(row[1] < END for row in rows["member_activity"])
    assert all(row[3] < END for row in rows["subscription_changes"])
    joined = {row[0]: row[4].date() for row in rows["workspace_members"]}
    assert all(row[1] >= joined[row[0]] for row in rows["member_activity"])


def test_primary_keys_are_unique(generated) -> None:
    _, rows = generated
    for table, width in {
        "workspaces": 1,
        "workspace_members": 1,
        "member_activity": 2,
        "subscription_changes": 1,
        "invoices": 1,
    }.items():
        keys = [row[:width] for row in rows[table]]
        assert len(keys) == len(set(keys)), table


def test_summary_matches_the_rows(generated) -> None:
    """The summary is the independent answer, so it must agree with what was written."""
    simulator, rows = generated
    created = {row[0]: row[5].date() for row in rows["workspaces"]}
    cells: dict[tuple[str, int], set[str]] = defaultdict(set)
    for _, day, workspace, _, messages, _ in rows["member_activity"]:
        if messages:
            start = created[workspace]
            cells[start.replace(day=1).isoformat(), (day - start).days // 30].add(workspace)
    expected = {
        (cohort, period): count
        for cohort, entry in simulator.summary.cohorts.items()
        for period, count in entry["messaged"].items()
    }
    assert {key: len(value) for key, value in cells.items()} == expected


def test_annual_customers_are_only_lost_at_renewal(generated) -> None:
    _, rows = generated
    first: dict[str, date] = {}
    churned = 0
    for _, workspace, kind, day, _, billing, _, _ in rows["subscription_changes"]:
        first.setdefault(workspace, day)
        if kind == "churn" and billing == "annual":
            churned += 1
            assert (day - first[workspace]) % timedelta(days=360) == timedelta(0)
    assert churned, "no annual churn to check"
