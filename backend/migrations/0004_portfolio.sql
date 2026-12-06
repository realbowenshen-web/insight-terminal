-- v4: 组合持仓（本地账本）
--
-- 为什么持仓要单独成表、且**不动自选池**：
--   自选池是"我在看什么"（无限加，不需要份额成本），
--   持仓是"我持有什么"（要有份额、成本、才能算盈亏和权重）。
--   两者混一张表会让"加自选"被迫填成本，用户就不加了。
--
-- 为什么 market 必须进主键：与 kline_daily 同因 —— 6 位代码不唯一，
-- 000001 在场外是华夏成长混合、在深市是平安银行，必须靠 market 分开。
CREATE TABLE IF NOT EXISTS portfolio (
    code       TEXT NOT NULL,
    market     TEXT NOT NULL,          -- sh/sz/bj/of
    kind       TEXT NOT NULL DEFAULT 'stock',   -- stock/etf/lof/fund_otc
    name       TEXT,
    shares     DOUBLE NOT NULL,        -- 股/份
    cost       DOUBLE NOT NULL,        -- 单位成本（元/份）
    opened_at  TEXT,                   -- 建仓日 YYYY-MM-DD，可空
    note       TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (code, market)
);

-- 组合快照：每次评估落一条，用于看"组合自己的净值曲线"随时间怎么走。
-- 没有它就只能看当天盈亏，看不出"我这套配置这半年走得怎么样"。
CREATE TABLE IF NOT EXISTS portfolio_snapshots (
    taken_at      TEXT PRIMARY KEY,
    total_value   DOUBLE,
    total_cost    DOUBLE,
    pnl           DOUBLE,
    pnl_pct       DOUBLE,
    hhi           DOUBLE,
    positions_json TEXT
);
