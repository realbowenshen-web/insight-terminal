"""市场位置：估值/情绪/风格的极值定位。

三块内容：
1. `bottom_lights()` —— 底部信号灯，逐项给读数、历史分位、触发状态。
2. `equity_bond()`   —— 股债性价比：沪深300全收益 / 中证全债 的归一比值与分位。
3. `style_rotation()` —— 风格轮动：中证红利 / 创业板指 的十年分位通道。

数据来源与口径：
- 中证指数官网 `csindex-home/perf/index-perf`：H00300（沪深300全收益）、
  H11001（中证全债）、000922（中证红利）、000852（中证1000）、930950（偏股基金指数）。
- 腾讯日K：399006（创业板指）、399370（国证成长）、399371（国证价值）。
- 新浪期货：IM0（中证1000 股指期货主力连续）。
- 东财 datacenter `RPTA_RZRQ_LSHJ`：两融。
- 蛋卷 `index_eva/detail`：指数 PE/PB/股息率与分位。

所有分位都是**历史分位**（当前值在样本中的位置），不是"未来收益预测"。
样本不足时返回 None，不用 0 或 50% 顶替。
"""
from __future__ import annotations

import json
import math
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Sequence

from . import sources

CSI_PERF = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
CSI_HEADERS = {
    "User-Agent": sources.UA,
    "Referer": "https://www.csindex.com.cn/",
}
TENCENT_KLINE = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
SOHU_HIS = "https://q.stock.sohu.com/hisHq"
SINA_FUTURES = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/"
    "var%20_IM0=/InnerFuturesNewService.getDailyKLine"
)
RZRQ = "https://datacenter-web.eastmoney.com/api/data/v1/get"

TRADING_DAYS = 252
#: 分位样本门槛。少于这个数不给分位 —— 两年不到的序列算"十年分位"是编数字。
MIN_SAMPLES = 250
#: 底部信号的冷却期（交易日）。同一次探底会连续多日触发，不去重会把一次底算成十次。
COOLDOWN = 60


class RegimeError(Exception):
    pass


# ---------------------------------------------------------------- 取数与缓存

_CACHE_TTL = 6 * 3600


def _cache_path(name: str) -> Path:
    from .db import data_dir

    d = data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"regime_{name}.json"


def _read_cache(name: str) -> list[list] | None:
    p = _cache_path(name)
    if not p.exists():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None
    if time.time() - float(obj.get("fetched_at") or 0) > _CACHE_TTL:
        return None
    rows = obj.get("rows")
    return rows if isinstance(rows, list) and rows else None


def _write_cache(name: str, rows: list[list]) -> None:
    try:
        _cache_path(name).write_text(
            json.dumps({"fetched_at": time.time(), "rows": rows}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def _csi_full(code: str) -> list[tuple[str, float]]:
    """中证指数官网全历史日线。返回 [(YYYY-MM-DD, close)]，升序。

    **重试一次**：这个端点偶发单次失败（同一天实测三次契约校验里红了一次，
    报的是"风格轮动整块缺字段"）。中证官网是单点，它抖一下整块界面就空白，
    而这类抖动绝大多数在第二次请求就恢复 —— 让用户看到空白比多花两秒糟。
    """
    cached = _read_cache(f"csi_{code}")
    if cached:
        return [(str(d), float(v)) for d, v in cached]
    last: RegimeError | None = None
    for _ in range(2):
        try:
            return _csi_fetch(code)
        except RegimeError as e:
            last = e
    raise last or RegimeError(f"中证指数官网 {code} 取数失败")


def _csi_fetch(code: str) -> list[tuple[str, float]]:
    try:
        r = sources._http_get(
            CSI_PERF,
            {"indexCode": code, "startDate": "20041231",
             "endDate": (date.today() + timedelta(days=1)).strftime("%Y%m%d")},
            headers=CSI_HEADERS,
            timeout=30,
        )
    except Exception as e:  # requests 的异常类型较多，这里统一归到源故障
        raise RegimeError(f"中证指数官网请求失败：{e}") from None
    if r.status_code != 200:
        raise RegimeError(f"中证指数官网 HTTP {r.status_code}")
    try:
        payload = r.json()
    except ValueError:
        raise RegimeError("中证指数官网返回非 JSON（疑似拦截页）") from None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list) or not data:
        raise RegimeError(f"中证指数官网无 {code} 数据")
    rows: list[tuple[str, float]] = []
    for it in data:
        d = str(it.get("tradeDate") or "")
        c = it.get("close")
        if len(d) != 8 or c is None:
            continue
        rows.append((f"{d[:4]}-{d[4:6]}-{d[6:]}", float(c)))
    if not rows:
        raise RegimeError(f"中证指数官网 {code} 无有效收盘价")
    rows.sort(key=lambda x: x[0])
    _write_cache(f"csi_{code}", [[d, v] for d, v in rows])
    return rows


def _tencent_full(code: str, market: str, start: str) -> list[tuple[str, float]]:
    """腾讯日K，按 2000 根分段向前翻页（单次上限实测 2000，超过回 param error）。"""
    sym = f"{market}{code}"
    out: dict[str, float] = {}
    end = date.today().strftime("%Y-%m-%d")
    for _ in range(8):
        try:
            r = sources._http_get(
                TENCENT_KLINE,
                {"param": f"{sym},day,{start},{end},2000,"},
                headers={"Referer": "https://gu.qq.com/"},
            )
        except Exception as e:
            raise RegimeError(f"腾讯日K请求失败：{e}") from None
        if r.status_code != 200:
            raise RegimeError(f"腾讯日K HTTP {r.status_code}")
        payload = r.json()
        node = ((payload.get("data") or {}).get(sym) or {}) if isinstance(payload, dict) else {}
        bars = node.get("day") or node.get("qfqday") or []
        if not bars:
            break
        for b in bars:
            if len(b) >= 3 and b[2] is not None:
                out[str(b[0])] = float(b[2])
        first = str(bars[0][0])
        if first <= start or len(bars) < 2000:
            break
        end = (datetime.strptime(first, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    if not out:
        raise RegimeError(f"腾讯日K无 {sym} 数据")
    return sorted(out.items())


def _sohu_full(code: str, market: str, start: str) -> list[tuple[str, float]]:
    """搜狐历史行情：一次请求拿全历史，不用翻页。

    🔴 为什么需要这一个：风格轮动要十年以上的日线，而 2026-12-06 实测
    东财 `push2his` RemoteDisconnected 与腾讯 `ifzq` HTTP 501 **同时**发生 ——
    只挂腾讯时「市场位置」的风格轮动整块空白，界面上看起来像功能没做。
    搜狐 `hisHq` 一次就回 4007 根（创业板指自 2010-06-01 起），
    是目前唯一不翻页就能拿全历史的免费源。

    代码前缀：指数 `zs_`（沪深都用 zs_），个股 `cn_`。本模块只取指数。
    报文列：[日期, 开, 收, 涨跌额, 涨跌幅, 最低, 最高, 成交量, 成交额, 换手]，
    倒序返回，这里统一排成正序。
    """
    sym = f"zs_{code}"
    try:
        r = sources._http_get(SOHU_HIS, {
            "code": sym, "start": start.replace("-", ""),
            "end": date.today().strftime("%Y%m%d"),
            "stat": "1", "order": "D", "period": "d"})
    except Exception as e:
        raise RegimeError(f"搜狐历史请求失败：{e}") from None
    if r.status_code != 200:
        raise RegimeError(f"搜狐历史 HTTP {r.status_code}")
    try:
        payload = json.loads(r.content.decode("utf-8", "replace"))
        hq = payload[0].get("hq") or []
    except (ValueError, IndexError, AttributeError):
        raise RegimeError("搜狐历史报文解析失败") from None
    out: dict[str, float] = {}
    for row in hq:
        if len(row) < 3:
            continue
        try:
            out[str(row[0])] = float(row[2])
        except (TypeError, ValueError):
            continue
    if not out:
        raise RegimeError(f"搜狐历史无 {sym} 数据")
    return sorted(out.items())


def _long_daily(code: str, market: str, start: str) -> list[tuple[str, float]]:
    """长历史日线：腾讯 → 搜狐。两家都给收盘价，够算相对强弱。

    与 `sources.fetch_kline_daily` 的区别：那条链（东财→腾讯→新浪）单次只回
    约 1000 根，够看 K 线、不够算十年分位。这里要的是**全历史**，所以单开一条。
    """
    errors: list[str] = []
    for fn, name in ((_tencent_full, "腾讯"), (_sohu_full, "搜狐")):
        try:
            return fn(code, market, start)
        except RegimeError as e:
            errors.append(f"{name}：{e}")
    raise RegimeError("；".join(errors))


def _sina_futures() -> list[tuple[str, float]]:
    """中证1000 股指期货主力连续（IM0）日线。"""
    cached = _read_cache("im0")
    if cached:
        return [(str(d), float(v)) for d, v in cached]
    try:
        # `symbol` 必须走 query 参数：拼在路径里会回 `(null)`（实测，不是接口挂了）
        r = sources._http_get(SINA_FUTURES, {"symbol": "IM0"},
                              headers={"Referer": "https://finance.sina.com.cn"})
    except Exception as e:
        raise RegimeError(f"新浪期货请求失败：{e}") from None
    if r.status_code != 200:
        raise RegimeError(f"新浪期货 HTTP {r.status_code}")
    text = r.text
    if "(null)" in text:
        raise RegimeError("新浪期货返回 null（合约不可用）")
    i, j = text.find("["), text.rfind("]")
    if i < 0 or j < i:
        raise RegimeError("新浪期货返回结构不符")
    try:
        arr = json.loads(text[i:j + 1])
    except ValueError:
        raise RegimeError("新浪期货报文解析失败") from None
    rows = []
    for it in arr:
        d, c = str(it.get("d") or ""), it.get("c")
        if d and c not in (None, ""):
            rows.append((d, float(c)))
    if not rows:
        raise RegimeError("新浪期货无有效收盘价")
    rows.sort(key=lambda x: x[0])
    _write_cache("im0", [[d, v] for d, v in rows])
    return rows


# ---------------------------------------------------------------- 统计工具


def _percentile(series: Sequence[float], v: float) -> float | None:
    """v 在 series 中的分位（含等于）。样本不足回 None。"""
    xs = [x for x in series if x is not None and math.isfinite(x)]
    if len(xs) < MIN_SAMPLES or v is None or not math.isfinite(v):
        return None
    n = sum(1 for x in xs if x <= v)
    return round(n / len(xs), 4)


def _quantile(series: Sequence[float], q: float) -> float | None:
    xs = sorted(x for x in series if x is not None and math.isfinite(x))
    if len(xs) < MIN_SAMPLES:
        return None
    # 线性插值分位点，与 numpy 的默认口径一致（这里不引 numpy）
    pos = (len(xs) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def _ratio(a: Sequence[tuple[str, float]], b: Sequence[tuple[str, float]]
           ) -> list[tuple[str, float]]:
    """两条序列按**共同交易日**对齐后相除。缺一边的日期直接不要。"""
    bm = dict(b)
    return [(d, v / bm[d]) for d, v in a if d in bm and bm[d]]


def _normalize(rows: Sequence[tuple[str, float]], base: str | None = None) -> list[tuple[str, float]]:
    """按 base（默认首日）归一为 1.0。"""
    if not rows:
        return []
    # `base=None` 不是"每行都满足条件"，必须单独取首行 ——
    # 否则锚点会被循环覆盖成**最后一天**，曲线整个倒过来（起点 0.66、终点 1.0）。
    anchor = rows[0][1] if base is None else None
    if base is not None:
        for d, v in rows:
            if d <= base:
                anchor = v
            else:
                break
    if not anchor:
        return []
    return [(d, v / anchor) for d, v in rows]


def _rolling_annualized(rows: Sequence[tuple[str, float]], window: int) -> list[tuple[str, float]]:
    """滚动 window 个交易日的年化收益（几何）。不足窗口的点跳过。"""
    out = []
    for i in range(window, len(rows)):
        p0, p1 = rows[i - window][1], rows[i][1]
        if p0 > 0 and p1 > 0:
            out.append((rows[i][0], (p1 / p0) ** (TRADING_DAYS / window) - 1))
    return out


def _forward_stats(rows: Sequence[tuple[str, float]], idxs: Sequence[int],
                   horizons: Sequence[int]) -> dict:
    """一组触发点在若干持有期后的胜率与平均收益。"""
    res: dict[str, Any] = {}
    closes = [v for _, v in rows]
    for h in horizons:
        rets = []
        for i in idxs:
            j = i + h
            if j < len(closes) and closes[i] > 0:
                rets.append(closes[j] / closes[i] - 1)
        label = {125: "6m", 250: "1y", 500: "2y"}.get(h, f"{h}d")
        res[label] = {
            "n": len(rets),
            "win_rate": round(sum(1 for r in rets if r > 0) / len(rets), 4) if rets else None,
            "avg": round(sum(rets) / len(rets), 4) if rets else None,
        }
    return res


def _dedupe(dates: Sequence[str], signals: Sequence[bool]) -> list[int]:
    """信号去重：两次触发间隔小于 COOLDOWN 个交易日视为同一次。"""
    picked: list[int] = []
    last = -10 ** 9
    for i, on in enumerate(signals):
        if on and i - last >= COOLDOWN:
            picked.append(i)
            last = i
    return picked


# ---------------------------------------------------------------- 底部信号灯


def _danjuan(symbol: str) -> dict:
    """蛋卷单指数估值。分位是**全历史**分位，样本长度见 `samples`。"""
    try:
        r = sources._http_get(
            f"https://danjuanfunds.com/djapi/index_eva/detail/{symbol}",
            None,
            headers={"User-Agent": sources.UA, "Referer": "https://danjuanfunds.com/"},
            timeout=12,
        )
    except Exception as e:
        raise RegimeError(f"蛋卷请求失败：{e}") from None
    if r.status_code != 200:
        raise RegimeError(f"蛋卷 HTTP {r.status_code}")
    payload = r.json()
    d = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(d, dict):
        raise RegimeError(f"蛋卷无 {symbol} 数据")
    return d


def _ten_year_yield() -> tuple[float | None, str | None]:
    """中国 10 年期国债收益率（%）。"""
    from . import valuation

    got = valuation.bond_yield(days=5)
    y = (got.get("cn") or {}).get("10y")
    return (float(y) if y is not None else None), got.get("date")


LIGHTS: list[dict] = [
    {"key": "hs300_pe", "name": "沪深300 市盈率分位", "group": "估值",
     "unit": "倍", "rule": "分位 ≤ 20%", "threshold": 0.20},
    {"key": "dividend_spread", "name": "红利股息率溢价", "group": "估值",
     "unit": "%", "rule": "≥ 十年 80% 分位", "threshold": 0.80},
    {"key": "pcr", "name": "300ETF 期权购沽比", "group": "恐慌",
     "unit": "", "rule": "购/沽持仓比 < 0.60", "threshold": 0.60},
    {"key": "im_basis", "name": "中证1000 期货贴水", "group": "恐慌",
     "unit": "%", "rule": "贴水 ≥ 三年 90% 分位", "threshold": 0.90},
    {"key": "margin", "name": "两融资金情绪", "group": "恐慌",
     "unit": "%", "rule": "≤ 五年 5% 分位", "threshold": 0.05},
    {"key": "fund_3y", "name": "偏股基金 3 年年化", "group": "亏损",
     "unit": "%", "rule": "< 0", "threshold": 0.0},
    {"key": "net_new_high", "name": "全市场 52 周净新高", "group": "恐慌",
     "unit": "%", "rule": "< -30%", "threshold": -30.0},
    {"key": "value_growth", "name": "价值成长比", "group": "恐慌",
     "unit": "", "rule": "≥ 十年 80% 分位", "threshold": 0.80},
]


def _fetch_net_new_high() -> dict:
    """全市场 52 周净新高占比：(新高 − 新低) / 有效样本 × 100（%）。

    数据源：TradingView 中国股票扫描器（与洞见财富 App 黄金坑同源）。
    不可达或返回异常时抛 RegimeError，由调用方如实置 available=False。
    """
    import requests
    url = "https://scanner.tradingview.com/china/scan"
    payload = {
        "markets": ["china"],
        "symbols": {"query": {"types": ["stock"]}},
        "columns": ["close", "high", "low", "price_52_week_high", "price_52_week_low"],
        "range": [0, 6000],
    }
    try:
        r = requests.post(
            url, json=payload,
            headers={"User-Agent": sources.UA, "Content-Type": "application/json"},
            timeout=4,
        )
    except Exception as e:
        raise RegimeError(f"52周净新高源不可达：{e}") from None
    if r.status_code != 200:
        raise RegimeError(f"52周净新高 HTTP {r.status_code}")
    data = r.json()
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise RegimeError("52周净新高返回空表")
    new_high = new_low = eligible = 0
    for item in rows:
        d = item.get("d") if isinstance(item, dict) else None
        if not isinstance(d, list) or len(d) < 5:
            continue
        close_v, hi_v, lo_v, w52_hi, w52_lo = d[0], d[1], d[2], d[3], d[4]
        if w52_hi is None or w52_lo is None or w52_hi <= 0 or w52_lo <= 0:
            continue
        eligible += 1
        hi_chk = hi_v if hi_v is not None else close_v
        lo_chk = lo_v if lo_v is not None else close_v
        if hi_chk is not None and hi_chk >= w52_hi * 0.999:
            new_high += 1
        if lo_chk is not None and lo_chk <= w52_lo * 1.001:
            new_low += 1
    if eligible < 500:
        raise RegimeError(f"52周净新高样本不足（{eligible}）")
    pct_val = (new_high - new_low) / eligible * 100.0
    return {
        "net_pct": round(pct_val, 2),
        "new_high": new_high,
        "new_low": new_low,
        "eligible": eligible,
    }


def _golden_pit_tier(lit: int) -> dict:
    """对齐洞见财富 App 黄金坑档位（只描述位置，不预测涨跌）。"""
    if lit >= 6:
        return {"level": "极度底部区", "tone": "warn", "desc": "多维度同时触及历史极值，高赔率左侧窗口"}
    if lit >= 4:
        return {"level": "底部信号聚集", "tone": "warn", "desc": "恐慌与低估共振，可分批布局核心资产"}
    if lit >= 2:
        return {"level": "局部偏冷", "tone": "flat", "desc": "部分维度走弱，结构性机会为主"}
    return {"level": "常态/非底部区", "tone": "flat", "desc": "未见系统性大底特征，按趋势与选股择优"}


def bottom_lights() -> dict:
    """六盏灯。任一灯的数据源不可用 → 该灯 `available=false`，不参与计数。"""
    out: list[dict] = []
    errors: list[str] = []

    def light(key: str, **kw: Any) -> None:
        base = next(x for x in LIGHTS if x["key"] == key)
        out.append({**base, **kw})

    # 1. 沪深300 PE 分位
    try:
        dj = _danjuan("SH000300")
        pe, pct = dj.get("pe"), dj.get("pe_percentile")
        pct = float(pct) if pct is not None else None
        light("hs300_pe", value=pe, percentile=pct, available=pct is not None,
              on=bool(pct is not None and pct <= 0.20),
              note=f"分位 {round(pct * 100, 1)}%" if pct is not None else "分位数据不足")
    except RegimeError as e:
        errors.append(str(e))
        light("hs300_pe", value=None, percentile=None, available=False, on=False, note="数据源不可用")

    # 2. 红利股息率 − 10 年国债
    dy = spread = None
    dy_date = None
    try:
        dj = _danjuan("SH000922")
        y = dj.get("yeild")
        dy = float(y) * 100 if y is not None else None
        dy_date = dj.get("date")
    except RegimeError as e:
        errors.append(str(e))
    try:
        ty, ty_date = _ten_year_yield()
    except Exception as e:
        ty, ty_date = None, None
        errors.append(f"国债收益率：{e}")
    if dy is not None and ty is not None:
        spread = round(dy - ty, 4)
        # 阈值用固定口径：十年 80% 分位对应的溢价水平约 3.2%。
        # 为什么不现场算分位：股息率历史序列没有公开接口，拿当前值反推分位是编数据。
        light("dividend_spread", value=spread, percentile=None, available=True,
              on=spread >= 3.2,
              note=f"股息率 {round(dy, 2)}% − 国债 {round(ty, 2)}%")
    else:
        light("dividend_spread", value=None, percentile=None, available=False, on=False,
              note="股息率或国债收益率缺失")

    # 3. 中证1000 期货贴水（期货低于现货为正的贴水）
    try:
        fut = _sina_futures()
        spot = _csi_full("000852")
        sm = dict(spot)
        basis_series = [(-(c - sm[d]) / sm[d] * 100) for d, c in fut if d in sm and sm[d]]
        bdates = [d for d, c in fut if d in sm and sm[d]]
        if not basis_series:
            raise RegimeError("期货与现货无共同交易日")
        cur = basis_series[-1]
        pct = _percentile(basis_series, cur)
        light("im_basis", value=round(cur, 3), percentile=pct, available=pct is not None,
              on=bool(pct is not None and pct >= 0.90),
              note=f"{bdates[-1]} · 样本 {len(basis_series)} 日"
                   + (f" · 分位 {round(pct * 100, 1)}%" if pct is not None else ""))
    except RegimeError as e:
        errors.append(str(e))
        light("im_basis", value=None, percentile=None, available=False, on=False, note="数据源不可用")

    # 4. 两融情绪：(融资净买入 − 融券净卖出) / 两融余额
    try:
        m = margin_sentiment()
        light("margin", value=m["value"], percentile=m["percentile"],
              available=m["value"] is not None,
              on=bool(m["percentile"] is not None and m["percentile"] <= 0.05),
              note=f"{m['date']} · 近一年 {m['year_low']} ~ {m['year_high']}")
    except RegimeError as e:
        errors.append(str(e))
        light("margin", value=None, percentile=None, available=False, on=False, note="数据源不可用")

    # 5. 偏股基金指数 3 年滚动年化
    try:
        rows = _csi_full("930950")
        roll = _rolling_annualized(rows, 756)
        if not roll:
            raise RegimeError("偏股基金指数历史不足 3 年")
        cur = roll[-1][1]
        light("fund_3y", value=round(cur * 100, 3), percentile=None, available=True,
              on=cur < 0, note=f"{roll[-1][0]} · 756 个交易日")
    except RegimeError as e:
        errors.append(str(e))
        light("fund_3y", value=None, percentile=None, available=False, on=False, note="数据源不可用")

    # 6. 价值 / 成长
    try:
        val = _long_daily("399371", "sz", "2015-01-01")
        gro = _long_daily("399370", "sz", "2015-01-01")
        r = _ratio(val, gro)
        if not r:
            raise RegimeError("国证价值与成长无共同交易日")
        cur = r[-1][1]
        pct = _percentile([v for _, v in r], cur)
        light("value_growth", value=round(cur, 4), percentile=pct, available=pct is not None,
              on=bool(pct is not None and pct >= 0.80),
              note=f"{r[-1][0]} · 样本 {len(r)} 日"
                   + (f" · 分位 {round(pct * 100, 1)}%" if pct is not None else ""))
    except RegimeError as e:
        errors.append(str(e))
        light("value_growth", value=None, percentile=None, available=False, on=False, note="数据源不可用")

    # 7. 300ETF 期权购/沽持仓比（购/沽 < 0.60 亮灯，与 App 口径一致）
    try:
        from . import options as opt_mod
        oc = opt_mod.option_chain("510300")
        c_oi = oc.get("call_oi") or 0
        p_oi = oc.get("put_oi") or 0
        if p_oi <= 0:
            raise RegimeError("300ETF 期权认沽持仓为 0")
        cp_ratio = c_oi / p_oi
        light("pcr", value=round(cp_ratio, 3), percentile=None, available=True,
              on=bool(cp_ratio < 0.60),
              note=f"购 {int(c_oi):,} 张 / 沽 {int(p_oi):,} 张 · 购/沽 < 0.60 示恐慌保护盘占优")
    except Exception as e:
        errors.append(f"300ETF期权PCR：{e}")
        light("pcr", value=None, percentile=None, available=False, on=False, note="数据源不可用")

    # 8. 全市场 52 周净新高占比（< -30% 亮灯）
    try:
        nh = _fetch_net_new_high()
        val_nh = nh["net_pct"]
        light("net_new_high", value=val_nh, percentile=None, available=True,
              on=bool(val_nh < -30.0),
              note=f"新高 {nh['new_high']} / 新低 {nh['new_low']}（样本 {nh['eligible']} 只）")
    except RegimeError as e:
        errors.append(str(e))
        light("net_new_high", value=None, percentile=None, available=False, on=False, note="数据源不可用")

    avail = [x for x in out if x["available"]]
    lit_count = sum(1 for x in avail if x["on"])
    im_light = next((x for x in out if x["key"] == "im_basis"), None)
    im_deep = bool(im_light and im_light.get("available") and im_light.get("on"))
    resonance = {
        "golden_pit_lit": lit_count,
        "golden_pit_ready": lit_count >= 4,
        "im_basis_deep": im_deep,
        "tier": _golden_pit_tier(lit_count),
        "summary": (
            f"黄金坑已亮 {lit_count}/{len(avail)} 盏"
            + (" · 中证1000贴水达极值" if im_deep else "")
        ),
    }
    return {
        "lights": out,
        "lit": lit_count,
        "available": len(avail),
        "total": len(out),
        "tier": _golden_pit_tier(lit_count),
        "resonance": resonance,
        "errors": errors,
    }


def margin_sentiment() -> dict:
    """两融资金情绪。

    口径：`(融资净买入 − 融券净卖出) / 两融余额`。
    为什么不用"除以成交额"：成交额的历史快照平台没有存，用今天的分母去除
    T+1 的分子是错配；两融余额与分子同源同日，比率可自洽。
    """
    params = {
        "reportName": "RPTA_RZRQ_LSHJ", "columns": "ALL",
        "sortColumns": "DIM_DATE", "sortTypes": "-1",
        "pageSize": "1250", "pageNumber": "1", "source": "WEB", "client": "WEB",
    }
    data = sources._get_json(RZRQ, params, "eastmoney_datacenter")
    rows = ((data.get("result") or {}).get("data") or []) if isinstance(data, dict) else []
    if not rows:
        raise RegimeError("两融数据为空")
    series = []
    for r in rows:
        d = str(r.get("DIM_DATE") or "")[:10]
        rz, rq, bal = r.get("RZJME"), r.get("RQJMG"), r.get("RZRQYE")
        if not d or rz is None or bal in (None, 0):
            continue
        # 源方金额单位为元；比率转成百分数便于阅读
        v = (float(rz) - float(rq or 0)) / float(bal) * 100
        series.append((d, v))
    if not series:
        raise RegimeError("两融净买入/余额缺失")
    series.sort(key=lambda x: x[0])
    vals = [v for _, v in series]
    cur = vals[-1]
    year = [v for d, v in series if d >= (date.today() - timedelta(days=365)).isoformat()]
    return {
        "date": series[-1][0],
        "value": round(cur, 4),
        "percentile": _percentile(vals, cur),
        "samples": len(vals),
        "year_low": round(min(year), 3) if year else None,
        "year_high": round(max(year), 3) if year else None,
    }


# ---------------------------------------------------------------- 股债性价比


def equity_bond() -> dict:
    """沪深300全收益 ÷ 中证全债，归一比值的历史分位。

    比值越低 = 股票相对债券越便宜。文章用的债端是"万得混合二级债基指数"
    （Wind 独有，无公开接口），这里换成中证全债 —— 公开、可复现，
    机制相同（股票相对债券的强弱），但数值与文章不可直接对照。
    """
    try:
        tr = _csi_full("H00300")
        bond = _csi_full("H11001")
    except RegimeError as e:
        return {"error": str(e)}
    common = sorted(set(d for d, _ in tr) & set(d for d, _ in bond))
    if len(common) < MIN_SAMPLES:
        return {"error": f"共同交易日仅 {len(common)} 天，不足以计算分位"}
    tm, bm = dict(tr), dict(bond)
    base = common[0]
    t0, b0 = tm[base], bm[base]
    ratio = [(d, (tm[d] / t0) / (bm[d] / b0)) for d in common]
    vals = [v for _, v in ratio]
    cur = vals[-1]
    pct_all = _percentile(vals, cur)
    five_years_ago = (date.today() - timedelta(days=365 * 5)).isoformat()
    recent = [v for d, v in ratio if d >= five_years_ago]
    pct_5y = _percentile(recent, cur) if len(recent) >= MIN_SAMPLES else None
    q15, q5, q50 = _quantile(vals, 0.15), _quantile(vals, 0.05), _quantile(vals, 0.50)
    signals = [v <= q15 for v in vals] if q15 is not None else []
    idxs = _dedupe(common, signals)
    trig = [{"date": common[i], "ratio": round(vals[i], 4)} for i in idxs]
    return {
        "base_date": base,
        "as_of": common[-1],
        "ratio": round(cur, 4),
        "percentile": pct_all,
        "percentile_5y": pct_5y,
        "samples": len(vals),
        "q05": None if q5 is None else round(q5, 4),
        "q15": None if q15 is None else round(q15, 4),
        "q50": None if q50 is None else round(q50, 4),
        "distance_to_q15": None if not q15 else round(cur / q15 - 1, 4),
        "triggers": trig,
        "forward": _forward_stats(
            [(d, tm[d]) for d in common], idxs, (125, 250, 500)) if idxs else {},
        "series": [{"date": d, "value": round(v, 4)} for d, v in ratio[-1200:]],
        "tr_series": _normalize([(d, tm[d]) for d in common], base)[-1200:],
        "bond_series": _normalize([(d, bm[d]) for d in common], base)[-1200:],
        "note": "股票端为沪深300全收益（含分红再投），债券端为中证全债",
    }


# ---------------------------------------------------------------- 风格轮动


def style_rotation(start: str = "2016-12-05") -> dict:
    """中证红利 ÷ 创业板指 的十年分位与双向极值。

    主口径用**价格指数**：红利全收益每年把约 5% 股息滚进去，比值会带一条
    单边向上的斜坡，直接看分位会虚高，把"趋势"读成"极值"。
    """
    try:
        growth = _long_daily("399006", "sz", "2016-01-01")
    except RegimeError as e:
        return {"error": str(e)}
    try:
        div = _csi_full("000922")
        div_source = "中证指数官网"
    except RegimeError as e:
        # 中证官网是单点，它挂了整块"风格轮动"就消失。腾讯有同一只指数
        # （sh000922），口径同为价格指数，先顶上并如实标注降级 ——
        # 一块空白比一个带降级说明的数字更没用。
        try:
            div = _long_daily("000922", "sh", "2016-01-01")
            div_source = "腾讯（中证官网不可用）"
        except RegimeError as e2:
            return {"error": f"红利指数取数失败：{e}；兜底也失败：{e2}"}
    gmap = dict(growth)
    rows = [(d, v / gmap[d]) for d, v in div if d in gmap and gmap[d] and d >= start]
    if len(rows) < MIN_SAMPLES:
        return {"error": f"{start} 以来共同交易日仅 {len(rows)} 天"}
    vals = [v for _, v in rows]
    dates = [d for d, _ in rows]
    cur = vals[-1]
    q15, q50, q85 = _quantile(vals, 0.15), _quantile(vals, 0.50), _quantile(vals, 0.85)

    def zone(v: float) -> str:
        if q85 is not None and v >= q85:
            return "偏红利"
        if q15 is not None and v <= q15:
            return "偏成长"
        return "中性"

    hi = [v >= q85 for v in vals] if q85 is not None else []
    lo = [v <= q15 for v in vals] if q15 is not None else []
    hi_idx, lo_idx = _dedupe(dates, hi), _dedupe(dates, lo)
    # 超额：高极值后看创业板是否跑赢红利；低极值后看红利是否跑赢创业板
    div_map = dict(div)
    g_idx = [dates[i] for i in hi_idx]
    l_idx = [dates[i] for i in lo_idx]

    def excess(idxs: list[str], win_asset: dict, lose_asset: dict) -> dict:
        rets = []
        for d in idxs:
            base = d
            end = (datetime.strptime(base, "%Y-%m-%d") + timedelta(days=365)).strftime("%Y-%m-%d")
            later = [x for x in dates if x > end]
            if not later:
                continue
            e = later[0]
            a0, a1 = win_asset.get(base), win_asset.get(e)
            b0, b1 = lose_asset.get(base), lose_asset.get(e)
            if None in (a0, a1, b0, b1) or not a0 or not b0:
                continue
            rets.append((a1 / a0 - 1) - (b1 / b0 - 1))
        return {"n": len(rets),
                "win_rate": round(sum(1 for r in rets if r > 0) / len(rets), 4) if rets else None,
                "avg": round(sum(rets) / len(rets), 4) if rets else None}

    return {
        "start": start,
        "as_of": dates[-1],
        "ratio": round(cur, 4),
        "percentile": _percentile(vals, cur),
        "q15": None if q15 is None else round(q15, 4),
        "q50": None if q50 is None else round(q50, 4),
        "q85": None if q85 is None else round(q85, 4),
        "zone": zone(cur),
        "samples": len(vals),
        "high_triggers": [{"date": d, "ratio": round(vals[dates.index(d)], 4)} for d in g_idx],
        "low_triggers": [{"date": d, "ratio": round(vals[dates.index(d)], 4)} for d in l_idx],
        "high_forward": excess(g_idx, gmap, div_map),
        "low_forward": excess(l_idx, div_map, gmap),
        "series": [{"date": d, "value": round(v, 4)} for d, v in rows[-1500:]],
        "source": div_source,
        "note": "红利用价格指数（000922），成长用创业板指（399006）"
                + ("" if div_source == "中证指数官网" else f"；红利取数走了兜底：{div_source}"),
    }


def equity_bond_fund() -> dict:
    """沪深300全收益 ÷ 中证偏股基金指数（930950）—— App「宏观择时 · 股债大底」对照口径。"""
    try:
        tr = _csi_full("H00300")
        pf = _csi_full("930950")
    except RegimeError as e:
        return {"error": str(e)}
    common = sorted(set(d for d, _ in tr) & set(d for d, _ in pf))
    if len(common) < MIN_SAMPLES:
        return {"error": f"共同交易日仅 {len(common)} 天，不足以计算分位"}
    tm, pm = dict(tr), dict(pf)
    base = common[0]
    t0, p0 = tm[base], pm[base]
    ratio = [(d, (tm[d] / t0) / (pm[d] / p0)) for d in common]
    vals = [v for _, v in ratio]
    cur = vals[-1]
    q15, q50, q85 = _quantile(vals, 0.15), _quantile(vals, 0.50), _quantile(vals, 0.85)
    return {
        "base_date": base,
        "as_of": common[-1],
        "ratio": round(cur, 4),
        "percentile": _percentile(vals, cur),
        "samples": len(vals),
        "q15": None if q15 is None else round(q15, 4),
        "q50": None if q50 is None else round(q50, 4),
        "q85": None if q85 is None else round(q85, 4),
        "series": [{"date": d, "value": round(v, 4)} for d, v in ratio[-1200:]],
        "note": "沪深300全收益（H00300）÷ 中证偏股基金指数（930950），与中证全债口径交叉对照",
    }


#: 长周期分位（250日价格位置）核心指数池 —— 对齐 App「市场 · 长周期分位」。
LONG_TERM_INDICES: list[tuple[str, str, str]] = [
    ("000001", "sh", "上证指数"),
    ("399001", "sz", "深证成指"),
    ("000300", "sh", "沪深300"),
    ("000905", "sh", "中证500"),
    ("000852", "sh", "中证1000"),
    ("399006", "sz", "创业板指"),
    ("000688", "sh", "科创50"),
    ("000922", "sh", "中证红利"),
]


def long_term_percentile(window: int = 250) -> dict:
    """多指数 250 日价格分位横比（与当日情绪温度严格隔离口径）。"""
    rows = []
    errors = []
    for code, mkt, name in LONG_TERM_INDICES:
        try:
            krows, src = sources.fetch_kline_daily(code, mkt, limit=max(window + 10, 260))
            closes = [k.close for k in krows if k.close is not None]
            if len(closes) < 60:
                errors.append(f"{name} 样本不足")
                continue
            sl = closes[-window:] if len(closes) >= window else closes
            cur = sl[-1]
            lo, hi = min(sl), max(sl)
            pos_pct = round((cur - lo) / (hi - lo) * 100, 1) if hi > lo else None
            rank_pct = round(sum(1 for x in sl if x <= cur) / len(sl) * 100, 1)
            ret_250 = round((cur / sl[0] - 1) * 100, 2) if sl[0] else None
            zone = (
                "低位区" if (rank_pct is not None and rank_pct <= 25)
                else "高位区" if (rank_pct is not None and rank_pct >= 75)
                else "中枢区"
            )
            rows.append({
                "code": code,
                "market": mkt,
                "name": name,
                "close": round(cur, 2),
                "low": round(lo, 2),
                "high": round(hi, 2),
                "pos_pct": pos_pct,
                "rank_pct": rank_pct,
                "ret_window_pct": ret_250,
                "samples": len(sl),
                "zone": zone,
                "as_of": krows[-1].date,
                "source": src,
            })
        except Exception as e:
            errors.append(f"{name}：{e}")
    return {
        "window": window,
        "rows": rows,
        "errors": errors,
        "note": f"近 {window} 个交易日收盘价历史分位（非当日情绪温度，二者口径独立）",
    }


def position() -> dict:
    """聚合：8 盏底部灯 + 股债性价比（双口径）+ 风格轮动（并发拉取，降低冷启动延迟）。"""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=4) as ex:
        f_lights = ex.submit(bottom_lights)
        f_eb = ex.submit(equity_bond)
        f_ebf = ex.submit(equity_bond_fund)
        f_st = ex.submit(style_rotation)
        return {
            "as_of": date.today().isoformat(),
            "lights": f_lights.result(),
            "equity_bond": f_eb.result(),
            "equity_bond_fund": f_ebf.result(),
            "style": f_st.result(),
        }
