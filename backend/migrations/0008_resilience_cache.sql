-- v8: 全平台数据源备灾缓存表（所有核心接口自动落盘最近一次成功快照）
CREATE TABLE IF NOT EXISTS api_cache (
    cache_key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    source TEXT,
    updated_at TEXT NOT NULL
);
