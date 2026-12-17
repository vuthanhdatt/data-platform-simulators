"""CLI for the application-database simulator."""

from __future__ import annotations

import logging
import sys
import time
from importlib import resources
from typing import Annotated

import typer

from simulators.appdb.simulator import AppSimulator, SimulatorConfig

app = typer.Typer(
    name="appdb-seeder",
    help="Creates and continuously mutates the simulated application database.",
    no_args_is_help=True,
    add_completion=False,
)

logger = logging.getLogger(__name__)


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s %(message)s",
        stream=sys.stdout,
        force=True,
    )


Dsn = Annotated[str, typer.Option(envvar="APPDB_DSN", help="postgresql://... DSN.")]
AdsUrl = Annotated[str | None, typer.Option(envvar="ADS_API_BASE_URL")]
AdsKey = Annotated[str | None, typer.Option(envvar="ADS_API_KEY")]
Seed = Annotated[int, typer.Option(envvar="SEEDER_SEED")]


def _simulator(dsn: str, ads_url: str | None, ads_key: str | None, seed: int) -> AppSimulator:
    return AppSimulator(
        SimulatorConfig(dsn=dsn, seed=seed, ads_api_base_url=ads_url, ads_api_key=ads_key)
    )


def _schema_sql() -> str:
    return resources.files("simulators.appdb").joinpath("schema.sql").read_text()


@app.command("init")
def init(dsn: Dsn = "", seed: Seed = 7) -> None:
    """Creates the application schema, tables and replica identities."""
    _configure_logging()
    _simulator(dsn, None, None, seed).apply_schema(_schema_sql())
    typer.echo("Application schema ready.")


@app.command("backfill")
def backfill(
    dsn: Dsn = "",
    days: Annotated[int, typer.Option(help="Days of history to generate.")] = 120,
    signups_per_day: Annotated[int, typer.Option()] = 40,
    ads_url: AdsUrl = None,
    ads_key: AdsKey = None,
    seed: Seed = 7,
    with_schema: Annotated[bool, typer.Option("--with-schema/--no-schema")] = True,
) -> None:
    """Generates historical users, sessions and events so cohorts exist at once."""
    _configure_logging()
    simulator = _simulator(dsn, ads_url, ads_key, seed)
    if with_schema:
        simulator.apply_schema(_schema_sql())
    counts = simulator.backfill(days=days, signups_per_day=signups_per_day)
    typer.echo(" ".join(f"{name}={count}" for name, count in counts.items()))


@app.command("run")
def run(
    dsn: Dsn = "",
    interval: Annotated[int, typer.Option(help="Seconds between rounds.")] = 30,
    signups: Annotated[int, typer.Option(help="New signups per round.")] = 5,
    rounds: Annotated[int, typer.Option(help="0 means run forever.")] = 0,
    ads_url: AdsUrl = None,
    ads_key: AdsKey = None,
    seed: Seed = 7,
) -> None:
    """Continuously mutates the database: signups, sessions, upgrades, churn, deletes."""
    _configure_logging()
    simulator = _simulator(dsn, ads_url, ads_key, seed)
    simulator.load_campaign_ids()
    completed = 0
    while rounds == 0 or completed < rounds:
        counts = simulator.step(signups=signups)
        logger.info("round=%s %s", completed + 1, counts)
        completed += 1
        if rounds == 0 or completed < rounds:
            time.sleep(interval)


@app.command("add-column")
def add_column(
    dsn: Dsn = "",
    table: Annotated[str, typer.Option(help="users|subscriptions|sessions|events")] = "users",
    column: Annotated[str, typer.Option()] = "marketing_opt_in",
    column_type: Annotated[str, typer.Option("--type")] = "text",
    seed: Seed = 7,
) -> None:
    """Adds a column to a source table, to demonstrate schema evolution end to end."""
    _configure_logging()
    _simulator(dsn, None, None, seed).add_column(table, column, column_type)
    typer.echo(f"Added {table}.{column} ({column_type}). The next CDC run will adopt it.")


if __name__ == "__main__":  # pragma: no cover
    app()
