# data-platform-simulators

The two simulated source systems behind the
[AWS + Snowflake data platform demo](https://github.com/il-demo-datvt): a mock
advertising API and a simulated application database.

They live here, and not in the platform's own repositories, because they are
scaffolding. A reader who opens the pipelines repository should find a CDC
pipeline, a landing zone and a set of DAGs — not nine hundred lines of fake ad
server in front of them.

```
                 ┌──────────────────┐        ┌────────────────────┐
  this repo  →   │  ads-api         │        │  appdb-seeder      │
                 │  FastAPI, :8000  │◄───────│  writes Postgres   │
                 └────────┬─────────┘ ids    └─────────┬──────────┘
                          │ REST                       │ logical replication
                          ▼                            ▼
                     data-platform-pipelines: dlt → Snowflake LANDING
```

| Image | Serves |
| --- | --- |
| `ghcr.io/vuthanhdatt/data-platform-simulators/ads-api` | the advertising API, on port 8000 |
| `ghcr.io/vuthanhdatt/data-platform-simulators/appdb-seeder` | the application-database seeder, as a one-shot task |

## The advertising API

A stand-in for a Meta/Google-Ads-style reporting API, deliberately awkward in
the ways those are awkward: `X-API-Key` auth, opaque cursor pagination with a
server-chosen page cap, 429s carrying `Retry-After`, a share of 500s, and —
the one that shapes the warehouse — **restatement**: recent days are revised,
so the same `stat_date` comes back more than once over time with a higher
`revision`.

That last behaviour is why the platform's landing zone is append-only and why
its ads source re-reads a week of history on every run. A source that only ever
told the truth once would make that design look like paranoia.

| Endpoint | |
| --- | --- |
| `GET /healthz` | no auth; campaign count and clock |
| `GET /v1/campaigns?updated_since=&cursor=&limit=` | campaign metadata, oldest change first |
| `GET /v1/insights?start_date=&end_date=&cursor=&limit=` | daily spend and performance |
| `POST /v1/_admin/tick` | advances the simulation by hand |

Responses are `{"data": [...], "next_cursor": "...", "has_more": true}`.

Configuration is all environment: `ADS_API_KEY`, `ADS_API_SEED`,
`ADS_API_CAMPAIGNS`, `ADS_API_HISTORY_DAYS`, `ADS_API_RATE_LIMIT_RATE`,
`ADS_API_FAILURE_RATE`, `ADS_API_TICK_SECONDS`. The two chaos rates default to
`0.0`, so tests are deterministic unless they ask not to be.

## The application-database seeder

Writes a product OLTP schema — `users`, `subscriptions`, `sessions`, `events` —
and keeps it moving. It models a funnel rather than emitting noise: users arrive
through a channel, paid channels carry a campaign id fetched from the API above,
some upgrade, engagement decays with a per-user retention propensity, and some
churn or ask to be deleted. Cohort retention and campaign attribution are only
meaningful downstream because of that shape.

Every table is created with **`REPLICA IDENTITY FULL`**. Without it a CDC delete
arrives as a bare primary key, and the SCD2 model downstream has nothing to
close a validity window with.

```bash
simulators-appdb init                                   # schema only
simulators-appdb backfill --days 120 --signups-per-day 40
simulators-appdb run --interval 30 --signups 5          # forever
simulators-appdb run --rounds 1 --signups 40            # one burst
simulators-appdb add-column --table users --column marketing_opt_in --type text
```

`APPDB_DSN`, `ADS_API_BASE_URL` and `ADS_API_KEY` are read from the environment.

### Nothing schedules this

By design. There is no Airflow DAG, no EventBridge rule and no long-running
service: an idle demo should cost nothing, and a scheduled data generator is a
thing to explain rather than a thing to show. Run it when you want fresh data.

| Where | How |
| --- | --- |
| Locally | `simulators-appdb run --rounds 1`, or the compose stack below |
| In a cloud environment | the **Seed an environment** workflow in the Actions tab (`workflow_dispatch`) |
| From a terminal | `./scripts/run-task.sh nonprod nonprod-appdb-seeder run --rounds 1` in the infra repository |

The workflow assumes the same OIDC deploy role the platform repositories use and
runs the `<env>-appdb-seeder` task definition. It changes the source database
and nothing else, so it is safe to run against `prod` — that is what `prod` is
for here.

### Demonstrating schema evolution

```bash
simulators-appdb add-column --table users --column marketing_opt_in --type text
```

Then let the next `ingest_app_db` run land it. The pipeline's schema contract is
`columns: evolve`, so the column appears in the landing zone without anybody
touching the pipeline — which is the whole demonstration, and the reason this is
a one-line command here rather than a DAG over there.

## The workspace product

A second, separate application: two years of a Slack-style team workspace, built
so that a retention analysis has something to find. Teams are the customers, and
they have members, message volume, per-seat or flat pricing, annual or monthly
billing, and one-time fees.

```bash
make workspace-seed    # new tables in the app's Postgres, plus .local/summary.json
make workspace-down    # drop those tables
```

It shares the `appdb` database on :55432 with the app simulator, so a Postgres
has to be running: `make up` in `data-platform-pipelines`, or the stack below.

The history is fixed by `SEED` and `END_DATE`: the same values give the same
rows. What is planted in it, and what an analysis should recover, is in
[docs/workspace-answer-key.md](docs/workspace-answer-key.md).

## Local development

```bash
uv sync --all-extras --group dev
docker compose -f compose/docker-compose.yml up -d --build
curl -s localhost:8000/healthz | jq
```

The compose stack is Postgres, the API, a one-shot `appdb-init` backfill and a
continuous `appdb-seeder`. It is for working on the *simulators*. To exercise a
pipeline, use the platform's own stack in `data-platform-pipelines`, which runs
these images from GHCR beside Airflow and Metabase.

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy src
uv run pytest -m "not appdb"                      # no Postgres needed
APPDB_DSN=postgresql://postgres:postgres@localhost:55432/appdb uv run pytest
```

## Repository secrets

| Secret | Used by |
| --- | --- |
| `AWS_DEPLOY_ROLE_ARN` | `seed.yml`, to assume the environment's deploy role over OIDC |
| `DISCORD_WEBHOOK_URL` | the failure notice on CI |

`GITHUB_TOKEN` publishes the images; no personal access token is needed.

## Licence

MIT. These are fake numbers about fake companies; take them.
