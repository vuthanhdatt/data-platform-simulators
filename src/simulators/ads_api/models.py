"""Simulation state for the mock advertising API."""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

CHANNELS = ("search", "social", "display", "video", "affiliate")
OBJECTIVES = ("conversions", "traffic", "awareness", "app_installs")
STATUSES = ("active", "paused", "ended")
COUNTRIES = ("VN", "SG", "TH", "ID", "PH", "MY")

#: Days of stats the API restates on every tick; real ad platforms keep
#: adjusting recent spend and conversions as attribution settles.
RESTATEMENT_WINDOW_DAYS = 3


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Campaign:
    """One advertising campaign."""

    campaign_id: str
    name: str
    channel: str
    objective: str
    status: str
    daily_budget_usd: float
    country: str
    started_on: date
    created_at: datetime
    updated_at: datetime

    def to_api(self) -> dict[str, Any]:
        """JSON shape returned by `/v1/campaigns`."""
        return {
            "campaign_id": self.campaign_id,
            "name": self.name,
            "channel": self.channel,
            "objective": self.objective,
            "status": self.status,
            "daily_budget_usd": round(self.daily_budget_usd, 2),
            "country": self.country,
            "started_on": self.started_on.isoformat(),
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass
class DailyStat:
    """One campaign's performance on one day."""

    campaign_id: str
    stat_date: date
    impressions: int
    clicks: int
    spend_usd: float
    conversions: int
    revision: int = 1
    updated_at: datetime = field(default_factory=_utc_now)

    def to_api(self) -> dict[str, Any]:
        """JSON shape returned by `/v1/insights`."""
        return {
            "campaign_id": self.campaign_id,
            "stat_date": self.stat_date.isoformat(),
            "impressions": self.impressions,
            "clicks": self.clicks,
            "spend_usd": round(self.spend_usd, 2),
            "conversions": self.conversions,
            "revision": self.revision,
            "updated_at": self.updated_at.isoformat(),
        }


class AdsSimulation:
    """Deterministic, in-memory advertising data with a tick-driven clock.

    Seeded from `seed`, so the same seed always produces the same campaigns and
    the same first set of stats. `tick()` is the only source of change, which
    keeps tests deterministic while still letting the compose stack drift over
    time by ticking on a timer.
    """

    def __init__(self, seed: int = 42, campaign_count: int = 24, history_days: int = 120) -> None:
        self.seed = seed
        self.history_days = history_days
        self._random = random.Random(seed)
        self.campaigns: dict[str, Campaign] = {}
        self.stats: dict[tuple[str, date], DailyStat] = {}
        self.ticks = 0
        self._build(campaign_count)

    # -- construction -----------------------------------------------------
    def _build(self, campaign_count: int) -> None:
        today = _utc_now().date()
        for index in range(campaign_count):
            campaign_id = self._campaign_id(index)
            channel = self._random.choice(CHANNELS)
            started_on = today - timedelta(days=self._random.randint(10, self.history_days))
            created = datetime.combine(started_on, datetime.min.time(), tzinfo=UTC) - timedelta(
                days=2
            )
            self.campaigns[campaign_id] = Campaign(
                campaign_id=campaign_id,
                name=f"{channel.title()} {self._random.choice(COUNTRIES)} "
                f"{self._random.choice(OBJECTIVES).replace('_', ' ').title()} {index + 1:02d}",
                channel=channel,
                objective=self._random.choice(OBJECTIVES),
                status=self._random.choices(STATUSES, weights=(6, 2, 2))[0],
                daily_budget_usd=float(self._random.randrange(50, 2000, 50)),
                country=self._random.choice(COUNTRIES),
                started_on=started_on,
                created_at=created,
                updated_at=created,
            )
        for campaign in self.campaigns.values():
            day = campaign.started_on
            while day <= today:
                if campaign.status == "ended" and day > campaign.started_on + timedelta(days=45):
                    break
                self.stats[(campaign.campaign_id, day)] = self._make_stat(campaign, day)
                day += timedelta(days=1)

    def _campaign_id(self, index: int) -> str:
        digest = hashlib.sha256(f"{self.seed}:{index}".encode()).hexdigest()[:10]
        return f"cmp_{digest}"

    def _make_stat(self, campaign: Campaign, day: date, revision: int = 1) -> DailyStat:
        rng = random.Random(f"{self.seed}:{campaign.campaign_id}:{day}:{revision}")
        weekday_factor = 0.75 if day.weekday() >= 5 else 1.0
        spend = campaign.daily_budget_usd * rng.uniform(0.55, 1.0) * weekday_factor
        cpm = rng.uniform(2.5, 9.0)
        impressions = int(spend / cpm * 1000)
        ctr = rng.uniform(0.004, 0.045)
        clicks = int(impressions * ctr)
        conversion_rate = (
            rng.uniform(0.01, 0.09)
            if campaign.objective == "conversions"
            else (rng.uniform(0.002, 0.02))
        )
        return DailyStat(
            campaign_id=campaign.campaign_id,
            stat_date=day,
            impressions=impressions,
            clicks=clicks,
            spend_usd=spend,
            conversions=int(clicks * conversion_rate),
            revision=revision,
            updated_at=_utc_now(),
        )

    # -- simulation -------------------------------------------------------
    def tick(self, campaign_changes: int = 3) -> dict[str, int]:
        """Advances the simulation: mutates campaigns and restates recent stats."""
        self.ticks += 1
        now = _utc_now()
        today = now.date()
        changed = 0
        for campaign in self._random.sample(
            list(self.campaigns.values()), min(campaign_changes, len(self.campaigns))
        ):
            choice = self._random.random()
            if choice < 0.4:
                campaign.daily_budget_usd = max(
                    50.0, campaign.daily_budget_usd * self._random.uniform(0.7, 1.4)
                )
            elif choice < 0.7:
                campaign.status = self._random.choice(STATUSES)
            else:
                campaign.name = f"{campaign.name.rsplit(' v', 1)[0]} v{self.ticks}"
            campaign.updated_at = now
            changed += 1

        restated = 0
        for campaign in self.campaigns.values():
            if campaign.status != "active":
                continue
            for offset in range(RESTATEMENT_WINDOW_DAYS):
                day = today - timedelta(days=offset)
                if day < campaign.started_on:
                    continue
                previous = self.stats.get((campaign.campaign_id, day))
                revision = (previous.revision + 1) if previous else 1
                self.stats[(campaign.campaign_id, day)] = self._make_stat(campaign, day, revision)
                restated += 1
        return {"campaigns_changed": changed, "stats_restated": restated, "tick": self.ticks}

    # -- queries -----------------------------------------------------------
    def list_campaigns(self, updated_since: datetime | None = None) -> list[Campaign]:
        """Campaigns updated at or after `updated_since`, oldest change first."""
        rows = sorted(self.campaigns.values(), key=lambda c: (c.updated_at, c.campaign_id))
        if updated_since is not None:
            rows = [c for c in rows if c.updated_at >= updated_since]
        return rows

    def list_stats(self, start: date, end: date) -> list[DailyStat]:
        """Daily stats between `start` and `end` inclusive."""
        rows = [stat for (_, day), stat in self.stats.items() if start <= day <= end]
        return sorted(rows, key=lambda s: (s.stat_date, s.campaign_id))
