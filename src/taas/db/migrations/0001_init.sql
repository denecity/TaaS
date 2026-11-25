-- TaaS 2 initial schema (ARCHITECTURE 13.2, IMPLEMENTATION_PLAN 3.9).
-- Aggregates are JSON documents in `data` with indexed columns for the fields queries filter on.

CREATE TABLE app_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE turtles (
    id         INTEGER PRIMARY KEY,
    swarm_id   TEXT,
    updated_at INTEGER NOT NULL,
    data       TEXT NOT NULL
);
CREATE INDEX turtles_swarm ON turtles (swarm_id);

CREATE TABLE swarms (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    updated_at INTEGER NOT NULL,
    data       TEXT NOT NULL
);

CREATE TABLE containers (
    id         TEXT PRIMARY KEY,
    swarm_id   TEXT,
    dim        TEXT NOT NULL,
    x          INTEGER NOT NULL,
    y          INTEGER NOT NULL,
    z          INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    data       TEXT NOT NULL
);
CREATE INDEX containers_swarm ON containers (swarm_id);
CREATE UNIQUE INDEX containers_pos ON containers (dim, x, y, z);

CREATE TABLE goals (
    id         TEXT PRIMARY KEY,
    swarm_id   TEXT NOT NULL,
    kind       TEXT NOT NULL,
    status     TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    data       TEXT NOT NULL
);
CREATE INDEX goals_swarm_status ON goals (swarm_id, status);

CREATE TABLE graphs (
    id         TEXT PRIMARY KEY,
    goal_id    TEXT NOT NULL,
    swarm_id   TEXT NOT NULL,
    version    INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    data       TEXT NOT NULL
);
CREATE INDEX graphs_goal ON graphs (goal_id);

CREATE TABLE graph_versions (
    graph_id TEXT NOT NULL,
    version  INTEGER NOT NULL,
    t        INTEGER NOT NULL,
    author   TEXT NOT NULL,
    patch    TEXT NOT NULL,
    PRIMARY KEY (graph_id, version)
);

CREATE TABLE tasks (
    id              TEXT PRIMARY KEY,
    graph_id        TEXT NOT NULL,
    swarm_id        TEXT NOT NULL,
    status          TEXT NOT NULL,
    assigned_turtle INTEGER,
    updated_at      INTEGER NOT NULL,
    data            TEXT NOT NULL
);
CREATE INDEX tasks_graph ON tasks (graph_id);
CREATE INDEX tasks_swarm_status ON tasks (swarm_id, status);
CREATE INDEX tasks_turtle ON tasks (assigned_turtle);

CREATE TABLE world_sections (
    dim        TEXT NOT NULL,
    sx         INTEGER NOT NULL,
    sy         INTEGER NOT NULL,
    sz         INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    data       BLOB NOT NULL,
    PRIMARY KEY (dim, sx, sy, sz)
);

CREATE TABLE registry (
    kind       TEXT NOT NULL,
    name       TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    data       TEXT NOT NULL,
    PRIMARY KEY (kind, name)
);

CREATE TABLE blueprints (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    meta       TEXT NOT NULL,
    data       BLOB NOT NULL
);

CREATE TABLE machines (
    id         TEXT PRIMARY KEY,
    swarm_id   TEXT,
    type       TEXT NOT NULL,
    status     TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    data       TEXT NOT NULL
);
CREATE INDEX machines_type ON machines (type);

CREATE TABLE sim_runs (
    id         TEXT PRIMARY KEY,
    created_at INTEGER NOT NULL,
    status     TEXT NOT NULL,
    data       TEXT NOT NULL
);

CREATE TABLE progression_status (
    swarm_id   TEXT NOT NULL,
    node_id    TEXT NOT NULL,
    status     TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (swarm_id, node_id)
);

CREATE TABLE task_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id  TEXT NOT NULL,
    graph_id TEXT,
    t        INTEGER NOT NULL,
    event    TEXT NOT NULL,
    data     TEXT NOT NULL
);
CREATE INDEX task_log_task ON task_log (task_id, id);

CREATE TABLE command_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    turtle_id  INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    t          INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    src        TEXT NOT NULL,
    ok         INTEGER NOT NULL,
    ms         INTEGER NOT NULL,
    data       TEXT NOT NULL
);
CREATE INDEX command_log_turtle ON command_log (turtle_id, t);
