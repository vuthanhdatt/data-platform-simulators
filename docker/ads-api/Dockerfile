# Mock advertising API: stands in for a Meta/Google-Ads-style reporting API.
#
# Base images come from the AWS public ECR mirror of Docker Hub's official
# library, not from Docker Hub itself. Docker Hub rate-limits anonymous pulls by
# IP, GitHub's hosted runners share a pool of them, and the result is a 429 or a
# bare "401 Unauthorized: incorrect username or password" on a public image.
# The mirror needs no credentials and is the same digest.
FROM ghcr.io/astral-sh/uv:0.9.9-python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev --extra api

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra api


FROM public.ecr.aws/docker/library/python:3.12-slim-bookworm AS runtime

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --from=builder --chown=app:app /app/src /app/src

WORKDIR /app
USER app
EXPOSE 8000

# Python, not curl: the ECS task definition runs with a read-only root
# filesystem and no apt layer, and `urllib` is already in the image. One fewer
# package is also one fewer CVE for Trivy to report on a container whose entire
# job is to serve made-up numbers.
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz', timeout=4)"]

CMD ["uvicorn", "simulators.ads_api.app:app", \
     "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
