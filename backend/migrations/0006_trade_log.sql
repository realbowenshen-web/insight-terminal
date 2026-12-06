-- v6: 交易账本（每一笔真实或模拟成交）
--
-- 为什么需要它，而不是继续用 portfolio 表的「份额 + 成本」两个数：
--   portfolio 只记录"我现在持有什么"，回答不了下面三个问题：
--     1. 我这套仓位是怎么变成现在这样的（分批建仓 / 中途加减仓 / 卖飞了没有）
--     2. 卖掉的那些赚了多少（已实现盈亏）
--     3. 我照着某个策略做了之后，实际表现如何（策略健康度）
--   而 portfolio 的净值曲线只能"按当前权重回溯"，那是假设出来的路径，
--   和真实操作路径本来就是两条线，不能拿它冒充业绩。
--
-- 为什么 book 要分 real / paper：
--   实盘与模拟必须各算各的。混在一起会让"模拟盘年化 40%"污染实盘胜率，
--   这种数字一旦上屏，比没有数字更糟。
--
-- 为什么 market 与 kind 都进表：
--   与 kline_daily / portfolio 同因 —— 6 位代码不唯一（000001 在场外是
--   华夏成长、在深市是平安银行）；kind 记录记账当天的判定，源端行业分类
--   变更时历史记录不跟着漂移。
CREATE SEQUENCE IF NOT EXISTS trade_log_id_seq;

CREATE TABLE IF NOT EXISTS trade_log (
    id         BIGINT PRIMARY KEY DEFAULT nextval('trade_log_id_seq'),
    book       TEXT NOT NULL DEFAULT 'real',      -- real 实盘 / paper 模拟
    trade_date TEXT NOT NULL,                     -- 成交日 YYYY-MM-DD
    code       TEXT NOT NULL,
    market     TEXT NOT NULL,                     -- sh/sz/bj/of
    kind       TEXT NOT NULL DEFAULT 'stock',     -- stock/etf/lof/index/fund_otc
    name       TEXT,
    side       TEXT NOT NULL,                     -- buy / sell
    price      DOUBLE NOT NULL,                   -- 成交价（场外基金为确认净值）
    shares     DOUBLE NOT NULL,                   -- 股/份
    fee        DOUBLE NOT NULL DEFAULT 0,         -- 佣金+印花税+过户费合计
    strategy   TEXT,                              -- 策略标签，用于归因
    note       TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trade_book_date ON trade_log (book, trade_date, id);
