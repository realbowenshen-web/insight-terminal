-- v5: 自选池加 market / kind —— 修「000001」三义冲突。
--
-- 旧表主键只有 code：上证指数(000001)、平安银行(000001)、华夏成长混合(000001)
-- 落在同一行上，谁后加谁覆盖。用户加了一只场外基金，结果自选里那行变成平安银行。
-- 这与 0003 修日K缓存是**同一类错误**：6 位代码在 A 股 + 基金 + 指数之间不唯一。
--
-- 迁移旧数据：按代码前缀推断市场（6/9 → sh，4/8 → bj，其余 → sz）。
-- kind 一律按代码重新判定（classify_kind），这里先落 'stock'，
-- 读取时由 `sources.classify_kind` 覆盖 —— 宁可重算也不写死错的。
CREATE TABLE IF NOT EXISTS watchlist_v5 (
    code TEXT NOT NULL,
    market TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'stock',
    name TEXT,
    note TEXT,
    added_at TEXT,
    group_name TEXT,
    PRIMARY KEY (code, market)
);

INSERT OR IGNORE INTO watchlist_v5 (code, market, kind, name, note, added_at, group_name)
SELECT code,
       CASE WHEN code LIKE '6%' OR code LIKE '9%' THEN 'sh'
            WHEN code LIKE '4%' OR code LIKE '8%' THEN 'bj'
            ELSE 'sz' END,
       'stock',
       name, note, added_at, group_name
FROM watchlist;

DROP TABLE watchlist;
ALTER TABLE watchlist_v5 RENAME TO watchlist;
