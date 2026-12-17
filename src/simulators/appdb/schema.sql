-- Application OLTP schema. Deliberately ordinary: a product database that
-- happens to be the source of truth for retention analysis.
CREATE SCHEMA IF NOT EXISTS app;

CREATE TABLE IF NOT EXISTS app.users (
    user_id                 uuid PRIMARY KEY,
    email                   text        NOT NULL,
    full_name               text        NOT NULL,
    country                 text        NOT NULL,
    signup_channel          text        NOT NULL,
    -- Links a signup to the advertising campaign that acquired it. This is the
    -- join that ties the two source systems together downstream.
    acquisition_campaign_id text,
    plan                    text        NOT NULL DEFAULT 'free',
    status                  text        NOT NULL DEFAULT 'active',
    created_at              timestamptz NOT NULL DEFAULT now(),
    updated_at              timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.subscriptions (
    subscription_id uuid PRIMARY KEY,
    user_id         uuid        NOT NULL REFERENCES app.users (user_id) ON DELETE CASCADE,
    plan            text        NOT NULL,
    mrr_usd         numeric(10, 2) NOT NULL,
    status          text        NOT NULL DEFAULT 'active',
    started_at      timestamptz NOT NULL,
    cancelled_at    timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.sessions (
    session_id       uuid PRIMARY KEY,
    user_id          uuid        NOT NULL REFERENCES app.users (user_id) ON DELETE CASCADE,
    device           text        NOT NULL,
    started_at       timestamptz NOT NULL,
    ended_at         timestamptz,
    duration_seconds integer,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.events (
    event_id    uuid PRIMARY KEY,
    user_id     uuid        NOT NULL REFERENCES app.users (user_id) ON DELETE CASCADE,
    session_id  uuid        REFERENCES app.sessions (session_id) ON DELETE SET NULL,
    event_name  text        NOT NULL,
    properties  jsonb       NOT NULL DEFAULT '{}'::jsonb,
    occurred_at timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS users_created_at_idx ON app.users (created_at);
CREATE INDEX IF NOT EXISTS sessions_user_started_idx ON app.sessions (user_id, started_at);
CREATE INDEX IF NOT EXISTS events_user_occurred_idx ON app.events (user_id, occurred_at);

-- REPLICA IDENTITY FULL makes Postgres put every column of the old row in the
-- WAL for an UPDATE or DELETE. Without it a delete only carries the key, and
-- the SCD2 history downstream could not record what the row looked like when
-- it was removed.
ALTER TABLE app.users         REPLICA IDENTITY FULL;
ALTER TABLE app.subscriptions REPLICA IDENTITY FULL;
ALTER TABLE app.sessions      REPLICA IDENTITY FULL;
ALTER TABLE app.events        REPLICA IDENTITY FULL;
