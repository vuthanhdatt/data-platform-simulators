"""Shared fixtures."""

from __future__ import annotations

import os

import pytest


@pytest.fixture
def appdb_dsn() -> str:
    """DSN of a Postgres the seeder may create its schema in, or skip."""
    dsn = os.environ.get("APPDB_DSN")
    if not dsn:
        pytest.skip("APPDB_DSN is not set; the appdb tests need a live Postgres.")
    return dsn
