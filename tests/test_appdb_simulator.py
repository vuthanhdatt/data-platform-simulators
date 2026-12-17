"""The seeder against a live Postgres: schema, backfill, change, evolution.

Marked `appdb` and skipped without `APPDB_DSN`, like the platform's own CDC
tests. What matters here is not that rows appear -- it is that the shapes the
downstream SCD2 model relies on are the ones this simulator produces.
"""

from __future__ import annotations

from importlib import resources

import psycopg2
import pytest

from simulators.appdb.simulator import AppSimulator, SimulatorConfig

pytestmark = pytest.mark.appdb


@pytest.fixture
def simulator(appdb_dsn: str) -> AppSimulator:
    sim = AppSimulator(SimulatorConfig(dsn=appdb_dsn, seed=11))
    with sim.connect() as connection, connection.cursor() as cursor:
        cursor.execute("DROP SCHEMA IF EXISTS app CASCADE")
    sim.apply_schema(resources.files("simulators.appdb").joinpath("schema.sql").read_text())
    return sim


def _count(sim: AppSimulator, table: str) -> int:
    with sim.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT count(*) FROM app.{table}")  # table names are fixed
        return int(cursor.fetchone()[0])


def test_backfill_populates_every_table(simulator: AppSimulator) -> None:
    """And reports what it actually wrote.

    The daily signup count is modulated by a weekly rhythm and a growth curve,
    so it is deliberately not `days * signups_per_day` -- flat cohorts would make
    the retention marts look like a spreadsheet. What must hold is that the
    reported counts are the rows that landed.
    """
    counts = simulator.backfill(days=10, signups_per_day=20)

    for table in ("users", "subscriptions", "sessions", "events"):
        assert counts[table] > 0, table
        assert _count(simulator, table) == counts[table], table


def test_replica_identity_is_full_so_deletes_carry_their_values(
    simulator: AppSimulator,
) -> None:
    """Without this a CDC delete arrives as a bare primary key.

    The SCD2 model closes a validity window using the row's last known values,
    so `REPLICA IDENTITY FULL` is the difference between a complete history and
    a tombstone.
    """
    with simulator.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT c.relname, c.relreplident
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'app' AND c.relkind = 'r'
            ORDER BY c.relname
            """
        )
        identities = dict(cursor.fetchall())
    assert identities, "the schema created no tables"
    assert set(identities.values()) == {"f"}, identities


def test_a_step_inserts_updates_and_sometimes_deletes(simulator: AppSimulator) -> None:
    """Every change kind the CDC pipeline has to carry, in one round.

    `days=40` is not padding: churn only touches users older than 30 days, and a
    round with no UPDATE in it would leave the SCD2 model's whole reason for
    existing unexercised.
    """
    simulator.backfill(days=40, signups_per_day=10)
    before = _count(simulator, "users")

    counts = simulator.step(signups=7)

    assert counts["inserted"] == 7
    assert counts["updated"] + counts["churned"] > 0, "a round with no UPDATE proves nothing"
    assert _count(simulator, "users") == before + 7 - counts["deleted"]


def test_add_column_is_visible_to_the_next_reader(simulator: AppSimulator) -> None:
    """Schema evolution starts here; the pipeline's job is to adopt it."""
    simulator.backfill(days=2, signups_per_day=5)
    simulator.add_column("users", "marketing_opt_in", "text")
    with simulator.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT data_type FROM information_schema.columns
            WHERE table_schema = 'app' AND table_name = 'users'
              AND column_name = 'marketing_opt_in'
            """
        )
        row = cursor.fetchone()
    assert row is not None and row[0] == "text"


def test_connect_rejects_a_missing_dsn() -> None:
    with pytest.raises((psycopg2.Error, ValueError)):
        AppSimulator(SimulatorConfig(dsn="")).connect()
