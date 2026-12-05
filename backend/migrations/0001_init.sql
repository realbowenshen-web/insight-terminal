-- v1: 基础库表。铁律：缺失=null 不补 0；行上记 source 与 fetched_at，可溯源。
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kline_daily (
    symbol     TEXT   NOT NULL,   -- 统一 6 位代码，如 600519
    date       TEXT   NOT NULL,   -- 交易日 YYYY-MM-DD
    open       DOUBLE,            -- 复权口径见 fqt 注记；取不到为 NULL
    close      DOUBLE,
    high       DOUBLE,
    low        DOUBLE,
    volume     DOUBLE,            -- 股/手（源方口径，不换算）
    amount     DOUBLE,            -- 元
    source     TEXT   NOT NULL,   -- eastmoney / tencent
    fqt        TEXT   NOT NULL,   -- qfq 前复权 / none
    fetched_at TEXT   NOT NULL,   -- 本地写入时刻（ISO8601 带时区）
    PRIMARY KEY (symbol, date, fqt)
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
