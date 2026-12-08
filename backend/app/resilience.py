"""全平台数据源高可用与备灾引擎（熔断 + 自动择优 + DuckDB 持久化快照兜底）。

核心机制：
1. Provider Health Registry：按源记录连续失败次数、熔断截止时间、平均耗时；
   连续失败 ≥2 次自动进入 180 秒短熔断，后续请求自动优先路由到健康且更快的备灾源。
2. DuckDB `api_cache` 持久化快照：每次任意源成功取数后自动落盘；
   当全部上游源瞬时不可达时，自动回放最近一次真实快照并标注缓存时间，
   彻底消灭界面裸露 RemoteDisconnected / 空白表。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import threading
import time
from typing import Any, Callable

from .db import connect

BJ = timezone(timedelta(hours=8))

_LOCK = threading.Lock()
_COOLDOWN_SECONDS = 180.0
_HEALTH: dict[str, dict[str, Any]] = {}

KNOWN_PROVIDERS: dict[str, str] = {
    "value300": "多多量化 (value300.cn) 主源",
    "eastmoney": "东方财富实时行情 (push2/push2his)",
    "eastmoney_dc": "东方财富数据中心 (datacenter)",
    "sina": "新浪财经行情与资金备灾源",
    "tencent": "腾讯财经 K线与分时备灾源",
    "danjuan": "蛋卷/雪球指数估值源",
    "xueqiu": "雪球个股历史估值源",
    "local_engine": "本地量化与DuckDB快照引擎",
}


def clean_err(err: Any) -> str:
    """将底层连接异常收敛为干净可读的中文简述，绝不向前端裸露 Python 异常栈。"""
    s = str(err or "")
    if "RemoteDisconnected" in s or "Connection aborted" in s or "ConnectionReset" in s:
        return "远端连接瞬断"
    if "timed out" in s.lower() or "timeout" in s.lower():
        return "请求超时"
    if "404" in s:
        return "接口未找到(404)"
    if "401" in s or "403" in s:
        return "源端鉴权受限"
    if "501" in s or "502" in s or "503" in s:
        return "上游网关繁忙"
    return s[:80] if len(s) > 80 else s


def record_success(provider: str, elapsed_ms: float) -> None:
    with _LOCK:
        st = _HEALTH.setdefault(provider, {"fails": 0, "cooldown_until": 0.0, "avg_ms": elapsed_ms, "ok_count": 0})
        st["fails"] = 0
        st["cooldown_until"] = 0.0
        st["ok_count"] = st.get("ok_count", 0) + 1
        st["avg_ms"] = round(st["avg_ms"] * 0.7 + elapsed_ms * 0.3, 1)
        st["last_ok_at"] = datetime.now(BJ).strftime("%H:%M:%S")


def record_failure(provider: str, err: str = "") -> None:
    now = time.time()
    with _LOCK:
        st = _HEALTH.setdefault(provider, {"fails": 0, "cooldown_until": 0.0, "avg_ms": 9999.0, "ok_count": 0})
        st["fails"] = st.get("fails", 0) + 1
        st["last_error"] = clean_err(err)
        if st["fails"] >= 2:
            st["cooldown_until"] = now + _COOLDOWN_SECONDS


def is_healthy(provider: str) -> bool:
    with _LOCK:
        st = _HEALTH.get(provider)
        if not st:
            return True
        return time.time() >= float(st.get("cooldown_until", 0.0))


def sort_providers(providers: list[tuple[str, Callable[[], Any]]]) -> list[tuple[str, Callable[[], Any]]]:
    """自动择优：
    - 健康源优先于熔断冷却源；
    - 首次未采样或仅采样 1 次时保持声明优先级（确保主源口径优先且单测顺序稳定）；
    - 采样 ≥3 次且主源明显慢于备源 (>1800ms) 时自动提速择优。
    """
    now = time.time()
    with _LOCK:
        def _key(idx_item: tuple[int, tuple[str, Callable[[], Any]]]):
            idx, (name, _) = idx_item
            st = _HEALTH.get(name)
            if not st:
                return (0, idx, 500.0)
            cooled = 1 if now < float(st.get("cooldown_until", 0.0)) else 0
            avg = float(st.get("avg_ms", 500.0))
            slow_penalty = 1 if (st.get("ok_count", 0) >= 3 and avg > 1800.0) else 0
            return (cooled, slow_penalty, idx, avg)
        return [item for _, item in sorted(enumerate(providers), key=_key)]


def health_snapshot() -> dict[str, dict[str, Any]]:
    now = time.time()
    with _LOCK:
        out: dict[str, dict[str, Any]] = {}
        all_keys = list(dict.fromkeys([*KNOWN_PROVIDERS.keys(), *_HEALTH.keys()]))
        for k in all_keys:
            v = _HEALTH.get(k) or {}
            rem = max(0, int(float(v.get("cooldown_until", 0.0)) - now))
            out[k] = {
                "label": KNOWN_PROVIDERS.get(k, k),
                "healthy": rem == 0,
                "cooldown_remaining_s": rem,
                "avg_ms": v.get("avg_ms"),
                "ok_count": v.get("ok_count", 0),
                "fails": v.get("fails", 0),
                "last_ok_at": v.get("last_ok_at"),
                "last_error": v.get("last_error"),
            }
        return out


def cache_stats() -> dict[str, Any]:
    try:
        conn = connect()
        try:
            cnt = conn.execute("SELECT count(*) FROM api_cache").fetchone()[0]
            latest = conn.execute("SELECT max(updated_at) FROM api_cache").fetchone()[0]
        finally:
            conn.close()
        return {"cached_entries": int(cnt or 0), "latest_updated_at": latest}
    except Exception:
        return {"cached_entries": 0, "latest_updated_at": None}


def clear_cache(prefix: str | None = None) -> int:
    try:
        conn = connect()
        try:
            if prefix:
                cnt = conn.execute("SELECT count(*) FROM api_cache WHERE cache_key LIKE ?", [f"{prefix}%"]).fetchone()[0]
                conn.execute("DELETE FROM api_cache WHERE cache_key LIKE ?", [f"{prefix}%"])
            else:
                cnt = conn.execute("SELECT count(*) FROM api_cache").fetchone()[0]
                conn.execute("DELETE FROM api_cache")
        finally:
            conn.close()
        return int(cnt or 0)
    except Exception:
        return 0


def cache_load(cache_key: str) -> tuple[Any, str | None, str | None] | None:
    try:
        conn = connect()
        try:
            row = conn.execute(
                "SELECT payload, source, updated_at FROM api_cache WHERE cache_key = ?",
                [cache_key],
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        return json.loads(row[0]), row[1], row[2]
    except Exception:
        return None


def cache_save(cache_key: str, payload: Any, source: str) -> None:
    try:
        raw = json.dumps(payload, ensure_ascii=False)
        now_s = datetime.now(BJ).isoformat(timespec="seconds")
        conn = connect()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO api_cache (cache_key, payload, source, updated_at) VALUES (?,?,?,?)",
                [cache_key, raw, source, now_s],
            )
        finally:
            conn.close()
    except Exception:
        pass


def run_with_fallback(
    cache_key: str,
    providers: list[tuple[str, Callable[[], dict]]],
    ttl_seconds: int = 300,
    validate: Callable[[dict], bool] | None = None,
    force_refresh: bool = False,
) -> dict:
    """统一多源备灾调用入口：
    1) 命中新鲜缓存直接返回；
    2) 按健康度+耗时自动择优依次尝试所有源；
    3) 任一源成功则写 DuckDB 缓存并返回；
    4) 全部源失败时自动回放 DuckDB 最近成功快照（永不裸崩）。
    """
    cached = cache_load(cache_key)
    if not force_refresh and cached is not None:
        payload, c_src, c_time = cached
        try:
            dt = datetime.fromisoformat(c_time or "")
            age = (datetime.now(BJ) - dt).total_seconds()
            if age <= ttl_seconds and isinstance(payload, dict) and (validate is None or validate(payload)):
                return {**payload, "source": c_src or payload.get("source"), "cached_at": c_time, "from_cache": True}
        except Exception:
            pass

    errors: list[str] = []
    ordered = sort_providers(providers)
    for name, fn in ordered:
        t0 = time.perf_counter()
        try:
            res = fn()
            elapsed = (time.perf_counter() - t0) * 1000.0
            if isinstance(res, dict) and (validate is None or validate(res)):
                record_success(name, elapsed)
                out = {**res, "source": res.get("source") or name, "from_cache": False}
                cache_save(cache_key, out, str(out["source"]))
                return out
            record_failure(name, "返回数据为空")
            errors.append(f"{name}: 空数据")
        except Exception as e:
            record_failure(name, str(e))
            errors.append(f"{name}: {clean_err(e)}")

    if cached is not None and isinstance(cached[0], dict):
        payload, c_src, c_time = cached
        return {
            **payload,
            "source": f"{c_src or '本地快照'}（备灾回放 {str(c_time or '')[:16]}）",
            "cached_at": c_time,
            "from_cache": True,
            "fallback_note": "实时上游瞬时繁忙，已自动无感切换至最近一次有效持久化快照",
        }

    raise RuntimeError("所有数据源及备灾源均暂不可用：" + "；".join(errors))
