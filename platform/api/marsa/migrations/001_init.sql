-- Project Marsa: platform database (HD-06). App data lives here too, in JSON (JSONB) tables.

create table apps (
    id                text primary key,                 -- random, unguessable, never changes (FR-04)
    title             text not null,
    owner             text not null,                    -- username from the directory
    status            text not null default 'active',   -- active | takendown | deleted
    status_reason     text,
    expires_at        timestamptz,                      -- optional (FR-03, FR-18)
    live_version      text,                             -- pointer switched on publish and rollback (FR-16, FR-17)
    scope             text not null default 'shared',   -- shared | viewer (HD-18, FR-32)
    write_rule        text not null default 'all',      -- all | editors (FR-28)
    classification    text not null,                    -- FR-36
    purpose           text not null,                    -- FR-36
    personal_data     boolean not null,                 -- FR-36: owner's answer
    created_at        timestamptz not null default now(),
    updated_at        timestamptz not null default now(),
    constraint apps_status check (status in ('active', 'takendown', 'deleted')),
    constraint apps_scope check (scope in ('shared', 'viewer')),
    constraint apps_write_rule check (write_rule in ('all', 'editors'))
);

-- Viewers, editors and co-owners: people or directory groups (FR-05, FR-12, FR-28).
create table app_members (
    app_id     text not null references apps(id) on delete cascade,
    kind       text not null,          -- viewer | editor | coowner
    ptype      text not null,          -- user | group
    principal  text not null,
    added_by   text not null,
    added_at   timestamptz not null default now(),
    primary key (app_id, kind, ptype, principal),
    constraint member_kind check (kind in ('viewer', 'editor', 'coowner')),
    constraint member_ptype check (ptype in ('user', 'group'))
);

create table versions (
    id              text primary key,
    app_id          text not null references apps(id) on delete cascade,
    number          int not null,
    filename        text not null,
    size_bytes      bigint not null,
    sha256          text not null,
    uploaded_by     text not null,
    uploaded_at     timestamptz not null default now(),
    -- scanning | invalid | pending_review | rejected | published
    state           text not null default 'scanning',
    findings        jsonb not null default '[]',
    summary         jsonb not null default '{}',
    needs_review    boolean not null default false,
    decided_by      text,
    decided_at      timestamptz,
    decision_reason text,
    published_at    timestamptz,
    unique (app_id, number)
);
create index versions_state on versions(state);

-- Shared app-data store (FR-27..FR-33): one row per key. scope '' = shared; username = private per viewer.
create table app_data (
    app_id      text not null references apps(id) on delete cascade,
    scope       text not null,
    key         text not null,
    value       jsonb not null,
    changed_by  text not null,
    changed_at  timestamptz not null default now(),
    primary key (app_id, scope, key)
);

-- sessionStorage per browser tab (HD-12, S-8): survives a reload, cleared when the session ends.
create table tab_data (
    app_id      text not null references apps(id) on delete cascade,
    tab_id      text not null,
    username    text not null,
    key         text not null,
    value       jsonb not null,
    expires_at  timestamptz not null,
    primary key (app_id, tab_id, key)
);
create index tab_data_expiry on tab_data(expires_at);

create table access_requests (
    app_id       text not null references apps(id) on delete cascade,
    username     text not null,
    requested_at timestamptz not null default now(),
    state        text not null default 'open',   -- open | granted | refused
    decided_by   text,
    decided_at   timestamptz,
    primary key (app_id, username)
);

-- In-portal notifications (owner: access requests, review outcome; data owner: new review).
create table notifications (
    id          bigserial primary key,
    username    text,            -- one person, or
    role        text,            -- everyone with this role
    app_id      text,
    kind        text not null,
    message     text not null,
    created_at  timestamptz not null default now(),
    read_at     timestamptz
);
create index notifications_user on notifications(username);

-- Privacy notice shown on first open of each app, per notice version (FR-37).
create table notice_acks (
    app_id          text not null references apps(id) on delete cascade,
    username        text not null,
    notice_version  int not null,
    acked_at        timestamptz not null default now(),
    primary key (app_id, username, notice_version)
);

-- "Read the platform rules" once (FR-26).
create table user_flags (
    username    text primary key,
    rules_acked timestamptz
);

-- Admin settings (admin page). Defaults in marsa/settings.py.
create table settings (
    key         text primary key,
    value       jsonb not null,
    changed_by  text not null,
    changed_at  timestamptz not null default now()
);

-- Background jobs (scan, publish): a job table instead of a queue product (HLD Components).
create table jobs (
    id          bigserial primary key,
    kind        text not null,
    payload     jsonb not null,
    state       text not null default 'queued',  -- queued | running | done | failed
    attempts    int not null default 0,
    run_after   timestamptz not null default now(),
    last_error  text,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);
create index jobs_queued on jobs(state, run_after) where state = 'queued';

-- Audit log (FR-21, NFR-07): append-only for every role, enforced in the database.
create table audit_log (
    id          bigserial primary key,
    at          timestamptz not null default clock_timestamp(),
    actor       text not null,
    roles       text,
    action      text not null,
    result      text not null default 'ok',
    app_id      text,
    version_id  text,
    source      text,
    detail      jsonb not null default '{}'
);
create index audit_at on audit_log(at);
create index audit_app on audit_log(app_id);
create index audit_actor on audit_log(actor);

create function audit_log_is_append_only() returns trigger language plpgsql as $$
begin
    raise exception 'audit_log is append-only';
end $$;
create trigger audit_log_no_update before update or delete on audit_log
    for each row execute function audit_log_is_append_only();
create trigger audit_log_no_truncate before truncate on audit_log
    for each statement execute function audit_log_is_append_only();
