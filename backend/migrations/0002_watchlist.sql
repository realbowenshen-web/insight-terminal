-- v2: 自选池 + 回测记录
CREATE TABLE IF NOT EXISTS watchlist (
    code       TEXT PRIMARY KEY,
    name       TEXT,
    note       TEXT,
    added_at   TEXT NOT NULL,
    group_name TEXT DEFAULT '默认'
);

CREATE TABLE IF NOT EXISTS backtest_runs (
    id          INTEGER PRIMARY KEY,
    code        TEXT NOT NULL,
    strategy    TEXT NOT NULL,
    params_json TEXT,
    config_json TEXT,
    stats_json  TEXT,
    oos_json    TEXT,
    warnings    TEXT,
    created_at  TEXT NOT NULL
);
