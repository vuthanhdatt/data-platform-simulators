# Application-database seeder: creates the simulated product schema and keeps
# it changing, so the CDC pipeline next door has something to carry.
#
# Run as a one-shot task -- `backfill` for history, `run --rounds N` for a burst
# of activity, `add-column` to demonstrate schema evolution. Nothing schedules
# it; see the repository README.
#
# Base images come from the AWS public ECR mirror of Docker Hub's official
# library, not from Docker Hub itself. Docker Hub rate-limits anonymous pulls by
# IP, GitHub's hosted runners share a pool of them, and the result is a 429 or a
# bare "401 Unauthorized: incorrect username or password" on a public image.
FROM ghcr.io/astral-sh/uv:0.9.9-python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Dependencies first, so a source-only change does not reinstall the world.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev --extra appdb

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra appdb


FROM public.ecr.aws/docker/library/python:3.12-slim-bookworm AS runtime

# libpq is what psycopg2 links against.
RUN apt-get update \
    && apt-get install --no-install-recommends -y libpq5 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --from=builder --chown=app:app /app/src /app/src

WORKDIR /app
USER app

# No HEALTHCHECK: this is a batch task, and a container that is meant to exit 0
# has no steady state to be healthy in. `run` without `--rounds` is the one
# long-lived mode, and compose watches the database rather than the seeder.

ENTRYPOINT ["simulators-appdb"]
CMD ["--help"]
