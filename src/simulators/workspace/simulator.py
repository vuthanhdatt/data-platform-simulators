"""Generates two years of a Slack-style workspace product.

Everything is derived from the seed and the end date, ids included, so two runs
with the same arguments write the same rows.
"""

from __future__ import annotations

import math
import random
import uuid
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import psycopg2
import psycopg2.extras

from simulators.workspace.truth import SEGMENTS, TARGETS, Behaviour

PERIOD_DAYS = 30
TERM_PERIODS = 12
COUNTRIES = ("VN", "SG", "TH", "ID", "PH", "MY")
CHANNELS = ("organic", "referral", "paid_search", "paid_social", "direct")
DEVICES = ("desktop", "web", "ios", "android")
DEVICE_WEIGHTS = (50, 20, 16, 14)
WEEKDAY_ACTIVE = 0.5
WEEKEND_ACTIVE = 0.08
#: Share of active days on which a member writes rather than only reads.
SENDS = 0.85

TABLES: dict[str, str] = {
    "workspaces": "workspace_id, name, segment, country, signup_channel, created_at, updated_at",
    "workspace_members": (
        "member_id, workspace_id, role, primary_device, joined_at, left_at, updated_at"
    ),
    "member_activity": (
        "member_id, activity_date, workspace_id, sessions_count, messages_sent,"
        " integrations_connected"
    ),
    "subscription_changes": (
        "change_id, workspace_id, change_type, effective_date, pricing_model, billing_period,"
        " seats, mrr_usd"
    ),
    "invoices": "invoice_id, workspace_id, kind, invoice_date, amount_usd",
}


@dataclass
class Member:
    """One person in a workspace. Days are offsets from the workspace's creation."""

    member_id: str
    device: str
    joined: int
    stops: int
    left: int | None
    active_rate: float


@dataclass
class Batch:
    """The rows of one cohort, keyed by table."""

    rows: dict[str, list[tuple[Any, ...]]] = field(
        default_factory=lambda: {table: [] for table in TABLES}
    )


@dataclass
class Summary:
    """Exact results from the generator's own state: the independent answer."""

    as_of: date
    cohorts: dict[str, dict[str, Any]] = field(default_factory=dict)
    revenue: dict[str, dict[int, float]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(float))
    )
    row_counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TABLES, 0))

    def to_json(self) -> dict[str, Any]:
        """Plain types, ready for `json.dump`."""
        return {
            "as_of": self.as_of.isoformat(),
            "targets": TARGETS,
            "row_counts": self.row_counts,
            "cohorts": self.cohorts,
            "mrr": {
                key: {str(period): round(value, 2) for period, value in sorted(periods.items())}
                for key, periods in sorted(self.revenue.items())
            },
        }


def month_starts(end_date: date, months: int) -> list[date]:
    """First days of the `months` calendar months ending with the one before `end_date`."""
    last = end_date - timedelta(days=1)
    index = last.year * 12 + last.month - 1
    return [date(i // 12, i % 12 + 1, 1) for i in range(index - months + 1, index + 1)]


class WorkspaceSimulator:
    """Generates the product's history, one monthly cohort at a time."""

    def __init__(self, end_date: date, seed: int = 7, behaviour: Behaviour | None = None) -> None:
        #: Exclusive: the last simulated day is the day before.
        self.end_date = end_date
        self.behaviour = behaviour or Behaviour()
        self._random = random.Random(seed)
        self.summary = Summary(as_of=end_date - timedelta(days=1))

    # -- helpers -----------------------------------------------------------
    def _id(self) -> str:
        return str(uuid.UUID(int=self._random.getrandbits(128), version=4))

    def _at(self, day: date) -> datetime:
        """A moment on that day, UTC."""
        seconds = self._random.randrange(86400)
        return datetime.combine(day, time(), tzinfo=UTC) + timedelta(seconds=seconds)

    # -- generation ----------------------------------------------------------
    def generate(self, months: int = 24, workspaces: int = 2000) -> Iterator[Batch]:
        """Yields one batch of rows per monthly cohort, oldest first."""
        starts = month_starts(self.end_date, months)
        spans = [(min(self._next_month(start), self.end_date) - start).days for start in starts]
        # Signups double over the history; a partial last month is prorated.
        weights = [(1 + index / max(months - 1, 1)) * span / 30 for index, span in enumerate(spans)]
        for index, (start, span) in enumerate(zip(starts, spans, strict=True)):
            batch = Batch()
            progress = index / max(months - 1, 1)
            for _ in range(round(workspaces * weights[index] / sum(weights))):
                created = start + timedelta(days=self._random.randrange(span))
                self._workspace(batch, index, progress, start, created)
            for table, rows in batch.rows.items():
                self.summary.row_counts[table] += len(rows)
            yield batch

    @staticmethod
    def _next_month(start: date) -> date:
        return date(start.year + start.month // 12, start.month % 12 + 1, 1)

    def _workspace(
        self, batch: Batch, cohort_index: int, progress: float, cohort: date, created: date
    ) -> None:
        b, rng = self.behaviour, self._random
        horizon = (self.end_date - created).days
        workspace_id = self._id()
        mix = [b.mix_first[s] + (b.mix_last[s] - b.mix_first[s]) * progress for s in SEGMENTS]
        segment = rng.choices(SEGMENTS, weights=mix)[0]
        fits = rng.random() < min(b.fit_first[segment] + b.fit_gain * progress, b.fit_cap)

        # The day the team stops using the product, possibly beyond the horizon.
        if fits:
            life = 120 + int(rng.expovariate(b.fit_monthly_hazard / PERIOD_DAYS))
        else:
            life = 3 + int(rng.expovariate(1 / b.unfit_mean_life_days))

        created_at = self._at(created)
        batch.rows["workspaces"].append(
            (
                workspace_id,
                f"Team {workspace_id[:6].upper()}",
                segment,
                rng.choice(COUNTRIES),
                rng.choice(CHANNELS),
                created_at,
                created_at,
            )
        )
        size = rng.randint(*b.team_size[segment])
        members = self._members(batch, workspace_id, created, created_at, size, fits, life, horizon)
        opened, messaged = self._activity(
            batch, workspace_id, created, members, fits, life, horizon
        )

        entry = self.summary.cohorts.setdefault(
            cohort.isoformat(), {"size": 0, "opened": {}, "messaged": {}}
        )
        entry["size"] += 1
        for name, periods in (("opened", opened), ("messaged", messaged)):
            for period in periods:
                entry[name][period] = entry[name].get(period, 0) + 1

        self._billing(
            batch, workspace_id, created, segment, cohort_index, members, fits, life, horizon
        )

    def _members(
        self,
        batch: Batch,
        workspace_id: str,
        created: date,
        created_at: datetime,
        size: int,
        fits: bool,
        life: int,
        horizon: int,
    ) -> list[Member]:
        b, rng = self.behaviour, self._random
        joins = [0] + [rng.randint(0, 14) for _ in range(size - 1)]
        members: list[Member] = []

        def add(joined: int, founder: bool) -> None:
            if joined >= min(life, horizon):
                return
            device = rng.choices(DEVICES, weights=DEVICE_WEIGHTS)[0]
            left: int | None = None
            if founder:
                stops = life
            elif rng.random() < b.member_bounce[device]:
                # Tried it and drifted off, but still holds a seat.
                stops = joined + 1 + int(rng.expovariate(1 / 10))
            else:
                stops = joined + 1 + int(rng.expovariate(b.member_monthly_hazard / PERIOD_DAYS))
                left = stops if stops < min(life, horizon) else None
            member = Member(
                self._id(), device, joined, min(stops, life), left, rng.uniform(0.7, 1.3)
            )
            members.append(member)
            joined_at = created_at if founder else self._at(created + timedelta(days=joined))
            left_at = self._at(created + timedelta(days=left)) if left is not None else None
            batch.rows["workspace_members"].append(
                (
                    member.member_id,
                    workspace_id,
                    "owner" if founder else "member",
                    device,
                    joined_at,
                    left_at,
                    left_at or joined_at,
                )
            )

        for position, joined in enumerate(joins):
            add(joined, founder=position == 0)
        if fits:
            # Hire towards a target headcount, which also replaces leavers.
            for day in range(PERIOD_DAYS, min(life, horizon), 10):
                growth = min((1 + b.seat_growth) ** (day / PERIOD_DAYS), b.max_growth)
                missing = size * growth - self._seats(members, day)
                hires = int(missing) + (rng.random() < missing - int(missing))
                for _ in range(hires):
                    add(day + rng.randrange(10), founder=False)
        return members

    @staticmethod
    def _seats(members: Sequence[Member], day: int) -> int:
        return sum(m.joined <= day and (m.left is None or m.left > day) for m in members)

    def _activity(
        self,
        batch: Batch,
        workspace_id: str,
        created: date,
        members: Sequence[Member],
        fits: bool,
        life: int,
        horizon: int,
    ) -> tuple[set[int], set[int]]:
        b, rng = self.behaviour, self._random
        rows = batch.rows["member_activity"]
        median = b.messages_median_fit if fits else b.messages_median_unfit
        volume = median * math.exp(rng.gauss(0, b.messages_sigma))
        initial = sum(m.joined <= 14 for m in members)
        # About 10 writing days per member in the first 30.
        per_day = max(volume / (initial * 10), 1.0)

        share = b.integration_share_fit if fits else b.integration_share_unfit
        integration_day = rng.randrange(14) if rng.random() < share else None
        opened: set[int] = set()
        messaged: set[int] = set()

        def record(member: Member, day: int, messages: int, integrations: int = 0) -> None:
            rows.append(
                (
                    member.member_id,
                    created + timedelta(days=day),
                    workspace_id,
                    1 + int(rng.random() * 5),
                    messages,
                    integrations,
                )
            )
            opened.add(day // PERIOD_DAYS)
            if messages:
                messaged.add(day // PERIOD_DAYS)

        first_weekday = created.weekday()
        for position, member in enumerate(members):
            founder = position == 0
            for day in range(member.joined, min(member.stops, horizon)):
                weekend = (first_weekday + day) % 7 >= 5
                rate = WEEKEND_ACTIVE if weekend else WEEKDAY_ACTIVE * member.active_rate
                # The founder sets the team up on day 0, and whoever joins looks in.
                connects = founder and day == integration_day
                if day != member.joined and not connects and rng.random() >= rate:
                    continue
                writes = (founder and day == 0) or rng.random() < SENDS
                messages = max(1, round(rng.gauss(per_day, per_day * 0.4))) if writes else 0
                record(member, day, messages, int(connects))

        # Abandoned is not the same as never opened: somebody may still look in
        # to read old messages, which a login-based metric would call retained.
        if life < horizon and rng.random() < b.linger_share:
            reader = members[0]
            until = min(life + rng.randint(60, 300), horizon)
            for day in range(life, until):
                if rng.random() < 0.12:
                    record(reader, day, 0)
        return opened, messaged

    def _billing(
        self,
        batch: Batch,
        workspace_id: str,
        created: date,
        segment: str,
        cohort_index: int,
        members: Sequence[Member],
        fits: bool,
        life: int,
        horizon: int,
    ) -> None:
        b, rng = self.behaviour, self._random
        paid_from = rng.randint(14, 45)
        converts = rng.random() < (b.convert_fit if fits else b.convert_unfit)
        if not converts or paid_from >= min(life, horizon):
            return
        model = "per_seat" if cohort_index >= b.per_seat_from_month else "flat"
        annual = rng.random() < b.annual_share[segment]
        billing = "annual" if annual else "monthly"
        first_paid = created + timedelta(days=paid_from)
        discount = 1 - b.annual_discount if annual else 1.0

        def price(seats: int) -> float:
            base = b.flat_price[segment] if model == "flat" else b.seat_price * seats
            return round(base * discount, 2)

        def change(kind: str, day: date, seats: int, mrr: float) -> None:
            batch.rows["subscription_changes"].append(
                (self._id(), workspace_id, kind, day, model, billing, seats, mrr)
            )

        def invoice(kind: str, day: date, amount: float) -> None:
            batch.rows["invoices"].append((self._id(), workspace_id, kind, day, round(amount, 2)))

        if rng.random() < b.onboarding_fee_share[segment]:
            invoice("one_time", first_paid, b.onboarding_fee[segment])

        key = f"{first_paid.replace(day=1).isoformat()}|{model}|{billing}"
        mrr = 0.0
        for period in range((horizon - paid_from - 1) // PERIOD_DAYS + 1):
            offset = paid_from + period * PERIOD_DAYS
            day = created + timedelta(days=offset)
            renews = not annual or period % TERM_PERIODS == 0
            if offset >= life and renews:
                # An annual customer who stopped using the product months ago
                # only shows up as lost revenue here, at renewal.
                change("churn", day, 0, 0.0)
                return
            if offset < life:
                seats = self._seats(members, offset)
                new = price(seats)
                if period == 0:
                    change("new", day, seats, new)
                    mrr = new
                elif new > mrr or (new < mrr and renews):
                    change("expansion" if new > mrr else "contraction", day, seats, new)
                    if annual and not renews:
                        left = TERM_PERIODS - period % TERM_PERIODS
                        invoice("recurring", day, (new - mrr) * left)
                    mrr = new
            if renews:
                invoice("recurring", day, mrr * (TERM_PERIODS if annual else 1))
            self.summary.revenue[key][period] += mrr


def write_batch(connection: psycopg2.extensions.connection, batch: Batch) -> None:
    """Inserts one cohort, parents before children, in one transaction."""
    with connection, connection.cursor() as cursor:
        for table, columns in TABLES.items():
            psycopg2.extras.execute_values(
                cursor,
                f"INSERT INTO app.{table} ({columns}) VALUES %s",
                batch.rows[table],
                page_size=5000,
            )
