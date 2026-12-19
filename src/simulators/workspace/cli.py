"""CLI for the workspace-product simulator."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Annotated

import psycopg2
import typer

from simulators.workspace.simulator import WorkspaceSimulator, write_batch

app = typer.Typer(
    name="workspace-seeder",
    help="Generates a Slack-style workspace product with known retention patterns.",
    no_args_is_help=True,
    add_completion=False,
)
logger = logging.getLogger(__name__)

Dsn = Annotated[str, typer.Option(envvar="APPDB_DSN", help="postgresql://... DSN.")]


def _schema_sql() -> str:
    return resources.files("simulators.workspace").joinpath("schema.sql").read_text()


@app.command("init")
def init(dsn: Dsn) -> None:
    """Creates the workspace tables."""
    connection = psycopg2.connect(dsn)
    with connection, connection.cursor() as cursor:
        cursor.execute(_schema_sql())
    connection.close()
    typer.echo("Workspace schema ready.")


@app.command("drop")
def drop(dsn: Dsn) -> None:
    """Drops the workspace tables and nothing else in the database."""
    connection = psycopg2.connect(dsn)
    with connection, connection.cursor() as cursor:
        cursor.execute(
            "DROP TABLE IF EXISTS app.invoices, app.subscription_changes, "
            "app.member_activity, app.workspace_members, app.workspaces"
        )
    connection.close()
    typer.echo("Workspace tables dropped.")


@app.command("backfill")
def backfill(
    dsn: Dsn,
    months: Annotated[int, typer.Option(min=1, help="Calendar months of history.")] = 24,
    workspaces: Annotated[int, typer.Option(min=1, help="Workspaces in total.")] = 2000,
    seed: Annotated[int, typer.Option(envvar="SEEDER_SEED")] = 7,
    end_date: Annotated[
        datetime | None,
        typer.Option(formats=["%Y-%m-%d"], help="First day not simulated. Default: today, UTC."),
    ] = None,
    summary: Annotated[
        Path, typer.Option(help="Where to write the generator's own exact results.")
    ] = Path("summary.json"),
) -> None:
    """Generates the whole history. Refuses to add to data that is already there."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stdout)
    init(dsn)
    simulator = WorkspaceSimulator((end_date or datetime.now(UTC)).date(), seed=seed)
    connection = psycopg2.connect(dsn)
    with connection, connection.cursor() as cursor:
        cursor.execute("SELECT EXISTS (SELECT 1 FROM app.workspaces)")
        row = cursor.fetchone()
        if row and row[0]:
            # The same seed would collide on primary keys and a different one
            # would mix two histories, making the summary wrong either way.
            typer.echo("app.workspaces is not empty; run `drop` first.", err=True)
            raise typer.Exit(1)
    for number, batch in enumerate(simulator.generate(months, workspaces), start=1):
        write_batch(connection, batch)
        logger.info(
            "cohort %s/%s: %s activity rows", number, months, len(batch.rows["member_activity"])
        )
    connection.close()
    summary.write_text(json.dumps(simulator.summary.to_json(), indent=1))
    typer.echo(" ".join(f"{k}={v}" for k, v in simulator.summary.row_counts.items()))


if __name__ == "__main__":  # pragma: no cover
    app()
