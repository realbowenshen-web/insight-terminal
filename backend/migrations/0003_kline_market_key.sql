-- v3: 日K缓存加 market —— 修复「上证指数 000001」与「平安银行 000001」互相覆盖。
--
-- 为什么必须改主键（血证 2026-12-06）：
--   symbol 只有 6 位代码，而 A 股代码在不同命名空间里会撞车：
--     000001 = 沪市「上证指数」，同时也是深市「平安银行」；
--     399001 = 深证成指；000300 = 沪深300（沪市指数，不是深市股票）。
--   旧主键 (symbol,date,fqt) 只认 6 位代码 ⇒ 后写的覆盖先写的。
--   实测库里 symbol='000001' 存的是 close=12.19 的**平安银行**，而择时页同一时刻
--   要的是 close=3618 的**上证指数**。用户打开平安银行详情，拿到的可能是上证曲线 ——
--   这不是显示错位，是**用错标的的价格做判断**，后果比崩溃严重。
--
-- 处理方式：kline_daily 是**纯缓存**（用户数据是 watchlist / backtest_runs），
-- 直接重建表，不保留旧行 —— 旧行的市场无法判定（000001 到底是指数还是股票，
-- 库内没有任何依据），保留就等于保留脏数据。代价只是下次访问重新拉一次。
DROP TABLE IF EXISTS kline_daily;

CREATE TABLE kline_daily (
    symbol     TEXT   NOT NULL,   -- 统一 6 位代码，如 600519 / 000001
    market     TEXT   NOT NULL,   -- sh / sz / bj —— 与 symbol 一起构成唯一标的
    date       TEXT   NOT NULL,   -- 交易日 YYYY-MM-DD
    open       DOUBLE,            -- 复权口径见 fqt；取不到为 NULL
    close      DOUBLE,
    high       DOUBLE,
    low        DOUBLE,
    volume     DOUBLE,            -- 股/手（源方口径，不换算）
    amount     DOUBLE,            -- 元；源不提供则 NULL（新浪日K无此字段）
    source     TEXT   NOT NULL,   -- eastmoney / tencent / sina
    fqt        TEXT   NOT NULL,   -- qfq 前复权 / none 未复权
    fetched_at TEXT   NOT NULL,   -- 本地写入时刻（ISO8601 带时区）
    PRIMARY KEY (symbol, market, date, fqt)
);
