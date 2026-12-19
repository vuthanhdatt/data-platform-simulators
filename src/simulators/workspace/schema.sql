-- The workspace product's OLTP schema. Table names do not overlap with the
-- `appdb` simulator's, so both products can live in one database.
CREATE SCHEMA IF NOT EXISTS app;

CREATE TABLE IF NOT EXISTS app.workspaces (
    workspace_id   uuid PRIMARY KEY,
    name           text        NOT NULL,
    segment        text        NOT NULL,
    country        text        NOT NULL,
    signup_channel text        NOT NULL,
    created_at     timestamptz NOT NULL,
    updated_at     timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS app.workspace_members (
    member_id      uuid PRIMARY KEY,
    workspace_id   uuid        NOT NULL REFERENCES app.workspaces (workspace_id) ON DELETE CASCADE,
    role           text        NOT NULL,
    primary_device text        NOT NULL,
    joined_at      timestamptz NOT NULL,
    left_at        timestamptz,
    updated_at     timestamptz NOT NULL
);

-- One row per member per day they opened the app. A daily rollup, not a row per
-- message: every retention question here is asked per day or coarser.
CREATE TABLE IF NOT EXISTS app.member_activity (
    member_id              uuid    NOT NULL
        REFERENCES app.workspace_members (member_id) ON DELETE CASCADE,
    activity_date          date    NOT NULL,
    workspace_id           uuid    NOT NULL,
    sessions_count         integer NOT NULL,
    messages_sent          integer NOT NULL,
    integrations_connected integer NOT NULL DEFAULT 0,
    PRIMARY KEY (member_id, activity_date)
);

-- Insert-only. A subscription kept as one mutable row would reach the warehouse
-- as its final state only, because the first CDC load is a snapshot, and no MRR
-- history could be rebuilt from it.
CREATE TABLE IF NOT EXISTS app.subscription_changes (
    change_id      uuid PRIMARY KEY,
    workspace_id   uuid           NOT NULL
        REFERENCES app.workspaces (workspace_id) ON DELETE CASCADE,
    change_type    text           NOT NULL,
    effective_date date           NOT NULL,
    pricing_model  text           NOT NULL,
    billing_period text           NOT NULL,
    seats          integer        NOT NULL,
    mrr_usd        numeric(12, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS app.invoices (
    invoice_id   uuid PRIMARY KEY,
    workspace_id uuid           NOT NULL
        REFERENCES app.workspaces (workspace_id) ON DELETE CASCADE,
    kind         text           NOT NULL,
    invoice_date date           NOT NULL,
    amount_usd   numeric(12, 2) NOT NULL
);

-- See appdb/schema.sql: a CDC delete must carry the row's last values.
ALTER TABLE app.workspaces           REPLICA IDENTITY FULL;
ALTER TABLE app.workspace_members    REPLICA IDENTITY FULL;
ALTER TABLE app.member_activity      REPLICA IDENTITY FULL;
ALTER TABLE app.subscription_changes REPLICA IDENTITY FULL;
ALTER TABLE app.invoices             REPLICA IDENTITY FULL;
