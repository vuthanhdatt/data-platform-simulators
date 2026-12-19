# Workspace product: answer key

What is planted in the data `simulators-workspace` generates, and what a correct
retention analysis should measure. The causes are in `Behaviour` and the expected
results in `TARGETS`, both in `src/simulators/workspace/truth.py`.

**Spoilers.** Stop here if you would rather find these yourself.

## Definitions

- **Active**: somebody in the workspace sent at least one message.
- **Period n**: days 30n to 30n+29 from the workspace's own first day, or from
  its first payment for revenue. Period 0 is the starting point.
- **Fit**: hidden, and in no table. Each team either gets lasting value or does
  not. Teams that fit leave at about 0.8% a month, and never in their first 120
  days; the rest last 45 days on average.

## Expected results

| Pattern | Expected | What causes it |
|---|---|---|
| Month-12 retention: small / SMB-mid / enterprise | 45% / 62% / 85% | Share of teams that fit, by segment |
| Curve shape | Falls until about month 4, then nearly flat | Teams that do not fit are gone by then |
| Month-3 retention, newest vs oldest cohorts, same segment | +15 points | The product fits 28 points more teams by the last cohort |
| The same, all segments blended | Positive but smaller | Small teams grow from 40% to 75% of signups, and they retain worst |
| Active in month 3, if 2,000 messages sent by day 30 | 93% | Teams that fit send about four times as many messages |
| Active in month 3, if not | 45% | Same |
| NDR at month 12, flat price | 90% | Nothing to expand, so only losses show |
| NDR at month 12, per seat | 140% | Surviving teams add about 3.4% more people a month |
| Annual plans, month 11 | 100% paying, fewer using | Leavers are only recorded at renewal |
| Onboarding fees | Counting them makes revenue retention collapse in month 1 | Charged once, to enterprise and a third of SMB |
| Opened vs messaged | Opened is higher | In 40% of abandoned teams, somebody still drops in to read |
| Member retention by device | Desktop best, then web, iOS, Android | Share of members who never take to the product |
| Integration in the first 14 days | Connected teams retain better | 55% of teams that fit connect one, 20% of the rest |

## Two things the data does not say

- **2,000 messages do not cause retention.** Fit drives both. Nor is 2,000 a
  cliff: retention rises smoothly with volume, and 2,000 is only where the
  article's 93% was calibrated to land. The same holds for integrations.
- **Month 12 is our choice.** The article gives good/great benchmarks (60% / 80%
  for SMB and mid-market, 70% / 90% for enterprise) without saying after how
  long.

No pattern is planted by country or signup channel. A difference there is noise.

## Checking an analysis

`backfill` writes `summary.json`: these targets, plus exact cohort counts and MRR
taken from the generator's own state. In data-platform-dbt,
`scripts/check_answer_key.py` compares the marts with both.
