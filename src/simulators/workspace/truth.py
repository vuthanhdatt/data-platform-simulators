"""What is planted in the workspace data, and what an analysis should recover.

`Behaviour` holds the causes: the knobs the generator reads. `TARGETS` holds the
effects: the numbers a correct analysis should measure. They are written down
separately on purpose. If the targets were computed from the knobs, changing a
knob would move both and no check could ever fail.

docs/workspace-answer-key.md explains each one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

SEGMENTS = ("small", "smb_mid", "enterprise")


@dataclass(frozen=True)
class Behaviour:
    """The causes."""

    #: Segment mix in the first and the last cohort; linear in between. The
    #: market widens towards small teams, which retain worst.
    mix_first: dict[str, float] = field(
        default_factory=lambda: {"small": 0.40, "smb_mid": 0.48, "enterprise": 0.12}
    )
    mix_last: dict[str, float] = field(
        default_factory=lambda: {"small": 0.75, "smb_mid": 0.22, "enterprise": 0.03}
    )
    #: Share of teams the product fits, in the first cohort...
    fit_first: dict[str, float] = field(
        default_factory=lambda: {"small": 0.42, "smb_mid": 0.60, "enterprise": 0.85}
    )
    #: ...and how much the improving product adds by the last one.
    fit_gain: float = 0.28
    fit_cap: float = 0.97
    #: Teams that fit leave slowly and steadily; the rest leave early.
    fit_monthly_hazard: float = 0.008
    unfit_mean_life_days: float = 45.0

    team_size: dict[str, tuple[int, int]] = field(
        default_factory=lambda: {"small": (3, 8), "smb_mid": (9, 18), "enterprise": (25, 45)}
    )
    #: Monthly headcount growth of a team that fits.
    seat_growth: float = 0.034
    max_growth: float = 1.8

    #: Median messages a team sends in its first 30 days (log-normal). Fit drives
    #: both this and retention; the message count itself causes nothing.
    messages_median_fit: float = 4500.0
    messages_median_unfit: float = 1100.0
    messages_sigma: float = 0.8

    #: Monthly cohort index at which new customers start paying per seat.
    per_seat_from_month: int = 8
    flat_price: dict[str, float] = field(
        default_factory=lambda: {"small": 49.0, "smb_mid": 149.0, "enterprise": 599.0}
    )
    seat_price: float = 8.0
    annual_discount: float = 0.2
    annual_share: dict[str, float] = field(
        default_factory=lambda: {"small": 0.25, "smb_mid": 0.40, "enterprise": 0.60}
    )
    convert_fit: float = 0.80
    convert_unfit: float = 0.15
    onboarding_fee_share: dict[str, float] = field(
        default_factory=lambda: {"small": 0.0, "smb_mid": 0.35, "enterprise": 1.0}
    )
    onboarding_fee: dict[str, float] = field(
        default_factory=lambda: {"small": 0.0, "smb_mid": 900.0, "enterprise": 4000.0}
    )

    integration_share_fit: float = 0.55
    integration_share_unfit: float = 0.20
    #: Share of abandoned teams where somebody still opens the app to read.
    linger_share: float = 0.40

    #: Members who try the product and never take to it, by primary device.
    member_bounce: dict[str, float] = field(
        default_factory=lambda: {"desktop": 0.08, "web": 0.18, "ios": 0.24, "android": 0.32}
    )
    member_monthly_hazard: float = 0.015


#: The effects. Rates are fractions. The check allows sampling error on top.
TARGETS: dict[str, float] = {
    "month_12_retention_small": 0.45,
    "month_12_retention_smb_mid": 0.62,
    "month_12_retention_enterprise": 0.85,
    "late_minus_early_same_segment": 0.15,
    "retained_if_2000_messages_by_day_30": 0.93,
    "retained_if_not": 0.45,
    "ndr_12_flat": 0.90,
    "ndr_12_per_seat": 1.40,
}
