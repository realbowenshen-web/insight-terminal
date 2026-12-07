-- v7: App 融合升级（自选四笔钱标签 / 额度宝每日快照 / 工作台信号日志）
ALTER TABLE watchlist ADD COLUMN IF NOT EXISTS bucket TEXT DEFAULT '';

CREATE TABLE IF NOT EXISTS quota_snapshots (
    snap_date TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT,
    region TEXT,
    status TEXT,
    status_text TEXT,
    max_amount DOUBLE,
    return_1y DOUBLE,
    fetched_at TEXT,
    PRIMARY KEY (snap_date, code)
);

CREATE TABLE IF NOT EXISTS signal_log (
    id BIGINT PRIMARY KEY,
    created_at TEXT NOT NULL,
    code TEXT NOT NULL,
    market TEXT NOT NULL,
    kind TEXT,
    name TEXT,
    strategy TEXT NOT NULL,
    action TEXT NOT NULL,
    price DOUBLE,
    reason TEXT,
    is_read INTEGER DEFAULT 0
);
