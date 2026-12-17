"""Generates and continuously mutates the application database.

The data has to be good enough that retention cohorts and campaign attribution
are meaningful, so the simulator models a real product funnel: users sign up
through a channel (often attributable to an advertising campaign), some upgrade
to a paid plan, engagement decays with a per-user retention propensity, and
some churn or ask to be deleted.
"""

from __future__ import annotations

import logging
import random
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg2
import psycopg2.extras
import requests

from simulators.appdb.ads_client import iter_campaigns

logger = logging.getLogger(__name__)

DEVICES = ("ios", "android", "web", "desktop")
COUNTRIES = ("VN", "SG", "TH", "ID", "PH", "MY")
CHANNELS = ("paid_search", "paid_social", "organic", "referral", "direct", "affiliate")
PAID_CHANNELS = {"paid_search", "paid_social", "affiliate"}
PLANS = {"free": 0.0, "starter": 12.0, "pro": 39.0, "business": 119.0}
EVENT_NAMES = (
    "app_open",
    "view_dashboard",
    "create_project",
    "invite_teammate",
    "export_report",
    "upgrade_clicked",
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class SimulatorConfig:
    """Knobs for the simulation."""

    dsn: str
    seed: int = 7
    ads_api_base_url: str | None = None
    ads_api_key: str | None = None
    #: Chance that a paid-channel signup carries a campaign id.
    attribution_rate: float = 0.85


class AppSimulator:
    """Writes simulated product activity into the application database."""

    def __init__(self, config: SimulatorConfig) -> None:
        self.config = config
        self._random = random.Random(config.seed)
        self._campaign_ids: list[str] = []

    # -- plumbing ---------------------------------------------------------
    def connect(self) -> psycopg2.extensions.connection:
        """Opens an autocommit connection to the application database."""
        connection = psycopg2.connect(self.config.dsn)
        connection.autocommit = True
        return connection

    def apply_schema(self, schema_sql: str) -> None:
        """Creates the schema, tables and replica identities."""
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(schema_sql)
        logger.info("Application schema applied.")

    def load_campaign_ids(self) -> list[str]:
        """Fetches campaign ids from the advertising API, for attribution.

        A signup that cannot be attributed is still a valid signup, so a
        failure that outlasts `ads_client`'s retries degrades to unattributed
        traffic rather than stopping the simulation. It is worth retrying all
        the same: `acquisition_campaign_id` is the only column joining the two
        simulated source systems, so losing it empties
        `mart_acquisition_retention`, the model the platform exists to produce.
        """
        if not self.config.ads_api_base_url:
            return []

        collected: list[str] = []
        try:
            collected = [
                str(row["campaign_id"])
                for row in iter_campaigns(self.config.ads_api_base_url, self.config.ads_api_key)
            ]
        except (requests.RequestException, RuntimeError, ValueError, KeyError) as exc:
            logger.warning("Could not load campaigns for attribution: %s", exc)
            return self._campaign_ids

        self._campaign_ids = collected
        logger.info("Loaded %s campaign ids for attribution.", len(collected))
        return collected

    # -- generation --------------------------------------------------------
    def _new_user(self, created_at: datetime) -> dict[str, object]:
        channel = self._random.choices(CHANNELS, weights=(25, 25, 20, 10, 15, 5))[0]
        campaign_id: str | None = None
        if (
            channel in PAID_CHANNELS
            and self._campaign_ids
            and self._random.random() < self.config.attribution_rate
        ):
            campaign_id = self._random.choice(self._campaign_ids)
        user_id = uuid.uuid4()
        return {
            "user_id": str(user_id),
            "email": f"user_{str(user_id)[:8]}@example.com",
            "full_name": f"User {str(user_id)[:6].upper()}",
            "country": self._random.choice(COUNTRIES),
            "signup_channel": channel,
            "acquisition_campaign_id": campaign_id,
            "plan": "free",
            "status": "active",
            "created_at": created_at,
            "updated_at": created_at,
        }

    def _retention_propensity(self, user_id: str) -> float:
        """A stable per-user probability of coming back on any given day."""
        return random.Random(f"{self.config.seed}:{user_id}").uniform(0.03, 0.55)

    def backfill(self, days: int = 120, signups_per_day: int = 40) -> dict[str, int]:
        """Creates historical users, sessions and events.

        Without history there are no cohorts to analyse, so this is what makes
        the retention marts meaningful on day one.
        """
        self.load_campaign_ids()
        today = _utc_now()
        counts = {"users": 0, "subscriptions": 0, "sessions": 0, "events": 0}
        users_rows: list[tuple[object, ...]] = []
        subscription_rows: list[tuple[object, ...]] = []
        session_rows: list[tuple[object, ...]] = []
        event_rows: list[tuple[object, ...]] = []

        for day_offset in range(days, 0, -1):
            signup_day = today - timedelta(days=day_offset)
            # A mild weekly rhythm plus growth, so cohorts differ from each other.
            weekday_factor = 0.7 if signup_day.weekday() >= 5 else 1.0
            growth = 1.0 + (days - day_offset) / max(days, 1) * 0.8
            for _ in range(int(signups_per_day * weekday_factor * growth)):
                created_at = signup_day + timedelta(
                    hours=self._random.randint(0, 23), minutes=self._random.randint(0, 59)
                )
                user = self._new_user(created_at)
                users_rows.append(tuple(user.values()))
                counts["users"] += 1

                propensity = self._retention_propensity(str(user["user_id"]))
                upgraded_on: datetime | None = None
                if self._random.random() < propensity * 0.6:
                    plan = self._random.choices(("starter", "pro", "business"), weights=(5, 3, 1))[
                        0
                    ]
                    upgraded_on = created_at + timedelta(days=self._random.randint(0, 21))
                    if upgraded_on <= today:
                        user["plan"] = plan
                        cancelled_at = None
                        status = "active"
                        if self._random.random() < 0.25:
                            cancelled_at = upgraded_on + timedelta(
                                days=self._random.randint(30, 150)
                            )
                            if cancelled_at > today:
                                cancelled_at = None
                            else:
                                status = "cancelled"
                        subscription_rows.append(
                            (
                                str(uuid.uuid4()),
                                str(user["user_id"]),
                                plan,
                                PLANS[plan],
                                status,
                                upgraded_on,
                                cancelled_at,
                                upgraded_on,
                                cancelled_at or upgraded_on,
                            )
                        )
                        counts["subscriptions"] += 1
                        users_rows[-1] = tuple(user.values())

                # Engagement: decays with days since signup, scaled by propensity.
                for since_signup in range(0, day_offset + 1):
                    decay = propensity * (0.97**since_signup)
                    if self._random.random() >= decay:
                        continue
                    started_at = created_at + timedelta(
                        days=since_signup, minutes=self._random.randint(0, 600)
                    )
                    if started_at > today:
                        break
                    duration = self._random.randint(45, 2700)
                    session_id = str(uuid.uuid4())
                    session_rows.append(
                        (
                            session_id,
                            str(user["user_id"]),
                            self._random.choice(DEVICES),
                            started_at,
                            started_at + timedelta(seconds=duration),
                            duration,
                            started_at,
                        )
                    )
                    counts["sessions"] += 1
                    for _ in range(self._random.randint(1, 5)):
                        event_rows.append(
                            (
                                str(uuid.uuid4()),
                                str(user["user_id"]),
                                session_id,
                                self._random.choice(EVENT_NAMES),
                                psycopg2.extras.Json({"ms": self._random.randint(50, 4000)}),
                                started_at + timedelta(seconds=self._random.randint(0, duration)),
                            )
                        )
                        counts["events"] += 1

        self._insert_batches(users_rows, subscription_rows, session_rows, event_rows)
        logger.info("Backfill complete: %s", counts)
        return counts

    def _insert_batches(
        self,
        users_rows: Sequence[tuple[object, ...]],
        subscription_rows: Sequence[tuple[object, ...]],
        session_rows: Sequence[tuple[object, ...]],
        event_rows: Sequence[tuple[object, ...]],
    ) -> None:
        statements = (
            (
                "INSERT INTO app.users (user_id, email, full_name, country, signup_channel,"
                " acquisition_campaign_id, plan, status, created_at, updated_at)"
                " VALUES %s ON CONFLICT (user_id) DO NOTHING",
                users_rows,
            ),
            (
                "INSERT INTO app.subscriptions (subscription_id, user_id, plan, mrr_usd, status,"
                " started_at, cancelled_at, created_at, updated_at)"
                " VALUES %s ON CONFLICT (subscription_id) DO NOTHING",
                subscription_rows,
            ),
            (
                "INSERT INTO app.sessions (session_id, user_id, device, started_at, ended_at,"
                " duration_seconds, created_at) VALUES %s ON CONFLICT (session_id) DO NOTHING",
                session_rows,
            ),
            (
                "INSERT INTO app.events (event_id, user_id, session_id, event_name, properties,"
                " occurred_at) VALUES %s ON CONFLICT (event_id) DO NOTHING",
                event_rows,
            ),
        )
        with self.connect() as connection, connection.cursor() as cursor:
            for sql, rows in statements:
                if rows:
                    psycopg2.extras.execute_values(cursor, sql, rows, page_size=1000)

    # -- continuous mutation -----------------------------------------------
    def step(self, signups: int = 5) -> dict[str, int]:
        """One round of live activity: signups, sessions, upgrades, churn, deletes.

        Every kind of change the CDC pipeline has to carry is represented here,
        deletes included, so the SCD2 history downstream is exercised rather
        than assumed.
        """
        counts = {"inserted": 0, "sessions": 0, "updated": 0, "churned": 0, "deleted": 0}
        now = _utc_now()
        with self.connect() as connection, connection.cursor() as cursor:
            for _ in range(signups):
                user = self._new_user(now)
                cursor.execute(
                    "INSERT INTO app.users (user_id, email, full_name, country, signup_channel,"
                    " acquisition_campaign_id, plan, status, created_at, updated_at)"
                    " VALUES (%(user_id)s, %(email)s, %(full_name)s, %(country)s,"
                    " %(signup_channel)s, %(acquisition_campaign_id)s, %(plan)s, %(status)s,"
                    " %(created_at)s, %(updated_at)s)",
                    user,
                )
                counts["inserted"] += 1

            # Sessions for recently active users.
            cursor.execute(
                "SELECT user_id FROM app.users WHERE status = 'active' ORDER BY random() LIMIT %s",
                (signups * 6,),
            )
            for (user_id,) in cursor.fetchall():
                duration = self._random.randint(45, 2700)
                session_id = str(uuid.uuid4())
                cursor.execute(
                    "INSERT INTO app.sessions (session_id, user_id, device, started_at,"
                    " ended_at, duration_seconds, created_at)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (
                        session_id,
                        user_id,
                        self._random.choice(DEVICES),
                        now,
                        now + timedelta(seconds=duration),
                        duration,
                        now,
                    ),
                )
                counts["sessions"] += 1
                cursor.execute(
                    "INSERT INTO app.events (event_id, user_id, session_id, event_name,"
                    " properties, occurred_at) VALUES (%s, %s, %s, %s, %s, %s)",
                    (
                        str(uuid.uuid4()),
                        user_id,
                        session_id,
                        self._random.choice(EVENT_NAMES),
                        psycopg2.extras.Json({"ms": self._random.randint(50, 4000)}),
                        now,
                    ),
                )

            # Plan upgrades: an UPDATE the SCD2 model must record as a new version.
            cursor.execute(
                "UPDATE app.users SET plan = %s, updated_at = %s WHERE user_id IN ("
                "  SELECT user_id FROM app.users WHERE plan = 'free' AND status = 'active'"
                "  ORDER BY random() LIMIT %s)",
                (self._random.choice(["starter", "pro", "business"]), now, max(signups // 2, 1)),
            )
            counts["updated"] += cursor.rowcount

            # Churn: another UPDATE, this time of status.
            cursor.execute(
                "UPDATE app.users SET status = 'churned', updated_at = %s WHERE user_id IN ("
                "  SELECT user_id FROM app.users WHERE status = 'active'"
                "  AND created_at < now() - interval '30 days' ORDER BY random() LIMIT %s)",
                (now, max(signups // 4, 1)),
            )
            counts["churned"] += cursor.rowcount

            # Erasure requests: a hard DELETE, which only logical replication sees.
            if self._random.random() < 0.3:
                cursor.execute(
                    "DELETE FROM app.users WHERE user_id IN ("
                    "  SELECT user_id FROM app.users WHERE status = 'churned'"
                    "  ORDER BY random() LIMIT 1)"
                )
                counts["deleted"] += cursor.rowcount
        return counts

    def add_column(self, table: str, column: str, column_type: str = "text") -> None:
        """Adds a column to a source table, to exercise schema evolution.

        The landing zone adopts the new column on the next run without any
        change to the pipeline code; a *type* change, by contrast, is rejected.
        """
        if table not in {"users", "subscriptions", "sessions", "events"}:
            raise ValueError(f"{table!r} is not an application table.")
        if not column.replace("_", "").isalnum():
            raise ValueError(f"{column!r} is not a valid column name.")
        if column_type.lower() not in {"text", "integer", "boolean", "numeric", "timestamptz"}:
            raise ValueError(f"{column_type!r} is not an allowed column type.")
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f'ALTER TABLE app.{table} ADD COLUMN IF NOT EXISTS "{column}" {column_type}'
            )
        logger.info("Added column %s.%s (%s).", table, column, column_type)
