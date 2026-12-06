"""行情源：东财为主、腾讯兜底。解析层隔离，任一源失败不污染另一源。

铁律：字段取不到就是 NULL 绝不补 0；源报错带源名与原因，不伪装空数据；
HTTP 200 但非 JSON（WAF 拦截页）按源故障处理。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import requests

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
TIMEOUT = 12

_session = requests.Session()
_session.headers.update({"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"})


class SourceError(Exception):
    def __init__(self, source: str, reason: str):
        self.source = source
        super().__init__(f"[{source}] {reason}")


def _num(s: Any) -> float | None:
    """源给空串/占位符一律 None，不补 0。"""
    if s is None:
        return None
    t = str(s).strip()
    if t in ("", "-", "null", "None", "--"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def _http_get(url: str, params: dict | None = None, **kw: Any):
    """**唯一的出网出口**。所有取数函数都走这里。

    为什么要收成一个函数：测试里原先 patch `requests.get`，而实现用的是
    `_session.get` —— patch 打空、用例偷偷打真网，还照样"通过"（血证：
    `test_parse_tencent_canned` 断言 2 根，实际拉回 500 根真数据却只是红在其他地方）。
    单一口子之后，测试只 patch 这一个函数就绝不会漏网。
    """
    kw.setdefault("timeout", TIMEOUT)
    return _session.get(url, params=params, **kw)


def _get_json_any(url: str, params: dict, source: str):
    """取 JSON 并完成"传输层 + 拦截页"两道判定，**不限定顶层是对象还是数组**。

    为什么要拆出来：新浪日K接口（getKLineData）顶层是**数组**，早先只有
    `_get_json` 强制 isinstance(dict)，数组会被判成"报文结构不符" ⇒ 新浪这个
    最后一道兜底永远用不上（血证 2026-12-06：补完新浪当日测试，
    `fetch_sina_kline` 直接报 `[sina] 报文结构不符: [{'day': ...`）。
    WAF 判定必须两条路共用：返回 HTML 拦截页时要报"疑似拦截页"而不是"空数据"。
    """
    try:
        r = _http_get(url, params)
    except requests.RequestException as e:
        raise SourceError(source, f"网络失败: {e}") from None
    if r.status_code != 200:
        raise SourceError(source, f"HTTP {r.status_code}")
    try:
        return r.json()
    except (json.JSONDecodeError, ValueError):
        raise SourceError(source, "返回非 JSON（疑似拦截页），按源故障处理") from None


def _get_json(url: str, params: dict, source: str) -> dict:
    data = _get_json_any(url, params, source)
    if not isinstance(data, dict):
        raise SourceError(source, f"报文结构不符: {str(data)[:120]}")
    return data


# ---------- 代码解析 ----------

def parse_symbol(raw: str) -> tuple[str, str]:
    """'sh600519'/'600519'/'sz000001'/'510300' -> (code, market)。不认识就报错，不猜。"""
    s = raw.strip().lower()
    m = re.fullmatch(r"(sh|sz|bj)?(\d{6})", s)
    if not m:
        raise ValueError(f"无法识别的代码: {raw!r}（支持 6 位数字或 sh/sz/bj 前缀）")
    pfx, code = m.group(1), m.group(2)
    if pfx:
        return code, pfx
    # 北交所新代码段 920xxx 以 9 开头，必须先于"9→沪"判断，
    # 否则 920000 会被误判成上证（沪市没有 92 开头的股票）。
    if code.startswith(("92", "43", "83", "87")):
        return code, "bj"
    # 可转债：110/111/113/118 在沪，12x（123/127/128）在深。
    # 必须在"1→深"之前判，否则 110xxx 会被送到深市（搜不到）。
    if code.startswith(("110", "111", "113", "118")):
        return code, "sh"
    if code[0] in "69":
        return code, "sh"
    # 5 开头 = 沪市基金（500/501/502/505/506/510-518/588），
    # 1 开头 = 深市基金与债券（15x/16x/18x/12x）。
    # 平台主打"选基"，不认 510300 这类 ETF 就是硬缺陷（血证：加入自选直接报错）。
    if code[0] == "5":
        return code, "sh"
    if code[0] in "03":
        return code, "sz"
    if code[0] == "1":
        return code, "sz"
    # 200xxx = 深市 B 股（900xxx 沪B 已被"9→沪"覆盖）
    if code[0] == "2":
        return code, "sz"
    if code[0] in "48":
        return code, "bj"
    raise ValueError(f"无法推断市场前缀: {code}（请带 sh/sz/bj 前缀）")


def to_secid(code: str, market: str) -> str:
    return ("1." if market == "sh" else "0." if market == "sz" else "2.") + code


# ---------- 日K ----------

@dataclass
class KlineRow:
    date: str
    open: float | None
    close: float | None
    high: float | None
    low: float | None
    volume: float | None
    amount: float | None


def fetch_eastmoney(code: str, market: str, limit: int = 500) -> list[KlineRow]:
    """东财日K。**注意 `lmt` 不生效**（实测 `lmt=30` 仍返回 6057 根全历史），
    真正生效的是 `beg`。所以这里按 limit 反推起始日期：
    交易日 ≈ 自然日 × 0.7，取 limit×2 个自然日足够覆盖 limit 根（含节假日与停牌）。

    为什么要卡窗口：一次全历史 ≈ 700KB JSON，选股要拉 40 只候选 ⇒ 28MB，
    慢且容易被端点限流。要全历史就自己传大 limit，别指望 `lmt`。
    """
    beg = (date.today() - timedelta(days=int(limit * 2) + 15)).strftime("%Y%m%d")
    data = _get_json(
        "https://push2his.eastmoney.com/api/qt/stock/kline/get",
        {
            "secid": to_secid(code, market),
            "fields1": "f1",
            "fields2": "f51,f52,f53,f54,f55,f56,f57",
            "klt": "101", "fqt": "1",
            "beg": beg, "end": "20500101", "lmt": str(limit),
        },
        "eastmoney",
    )
    klines = (data.get("data") or {}).get("klines") or []
    if not klines:
        raise SourceError("eastmoney", "返回空行集")
    rows = []
    for line in klines:
        p = line.split(",")
        g = lambda i: _num(p[i]) if len(p) > i else None
        rows.append(KlineRow(p[0], g(1), g(2), g(3), g(4), g(5), g(6)))
    return rows


def fetch_tencent(code: str, market: str, limit: int = 500) -> list[KlineRow]:
    sym = f"{market}{code}"
    data = _get_json(
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
        {"param": f"{sym},day,,,{limit},qfq"}, "tencent",
    )
    node = (data.get("data") or {}).get(sym) or {}
    lines = node.get("qfqday") or node.get("day") or []
    if not lines:
        raise SourceError("tencent", "返回空行集")
    rows = []
    for p in lines:
        g = lambda i: _num(p[i]) if len(p) > i else None
        rows.append(KlineRow(str(p[0]), g(1), g(2), g(3), g(4), g(5), g(6)))
    return rows


def fetch_sina_kline(code: str, market: str, limit: int = 500) -> list[KlineRow]:
    """新浪日K —— **第三家兜底**，指数/个股/ETF 全覆盖。

    为什么非要有它：2026-12-06 实测东财 `push2his` 直接 RemoteDisconnected、
    腾讯 `ifzq` 返回 WAF 拦截页（HTTP 501）。只有两家时，指数择时整块变成
    「网络失败 + HTTP 501」，用户读到的是"这个平台没有择时功能"。同一时刻新浪
    给出完整 300 根，且 12-04 收盘 3618.689 与实时报价 3618.69 **完全一致**。

    口径差异（必须写进返回值，不能假装和东财一样）：
    - **不复权**（接口无 qfq 参数）。除权除息日前后会出现跳空，回测遇近期除权股会失真；
      所以 `fetch_kline_daily` 会回传 fqt='none'，界面/缓存按"未复权"标注。
    - **无成交额**（amount 恒为 None），不补 0。
    - `datalen` 实测上限约 1023 根，超出按 1023 截断。
    """
    sym = f"{market}{code}"
    datalen = max(1, min(int(limit), 1023))
    data = _get_json_any(
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        "CN_MarketData.getKLineData",
        {"symbol": sym, "scale": "240", "ma": "no", "datalen": str(datalen)},
        "sina",
    )
    if not isinstance(data, list) or not data:
        raise SourceError("sina", "返回空行集")
    rows = []
    for p in data:
        if not isinstance(p, dict):
            continue
        day = str(p.get("day") or "")[:10]
        if not day:
            continue
        rows.append(KlineRow(
            day,
            _num(p.get("open")), _num(p.get("close")),
            _num(p.get("high")), _num(p.get("low")),
            _num(p.get("volume")),
            None,               # 该源不提供成交额 —— 缺失就是缺失
        ))
    if not rows:
        raise SourceError("sina", "返回空行集")
    return rows


def fqt_of(source: str) -> str:
    """该日K源的复权口径。新浪日K接口没有复权参数 ⇒ 'none'，其余为前复权。

    单独成函数是为了让「口径」只有一个定义：缓存写入、接口回传、界面标注
    三处都调它，避免某处写死字符串导致同一条序列被标成两种口径。
    """
    return "none" if source == "sina" else "qfq"


def fetch_kline_daily(code: str, market: str,
                      limit: int = 500) -> tuple[list[KlineRow], str]:
    """日K：东财 → 腾讯 → 新浪。

    **三家不是冗余，是必需**（2026-12-06 血证）：东财 `push2his` 整段
    RemoteDisconnected，腾讯 `ifzq` 被 WAF 拦成 HTTP 501，两家同时不可用
    在过去一周里发生过不止一次。只挂两家时择时页直接空白。

    返回 (行集, 源名)。源名要一路传到界面与缓存 —— 不同源的口径不同
    （新浪不复权、无成交额），不标出来就等于让用户把两套口径当一套用。
    """
    errors = []
    for name, fn in (("eastmoney", fetch_eastmoney),
                     ("tencent", fetch_tencent),
                     ("sina", fetch_sina_kline)):
        try:
            return fn(code, market, limit), name
        except SourceError as e:
            errors.append(str(e))
    raise SourceError("all", "；".join(errors))


# ---------- 分时 ----------

def fetch_minute(code: str, market: str) -> list[dict]:
    """当日分时：时间/价/量。"""
    data = _get_json(
        "https://push2.eastmoney.com/api/qt/stock/trends2/get",
        {"secid": to_secid(code, market), "fields1": "f1",
         "fields2": "f51,f53,f56", "iscr": 0, "ndays": 1},
        "eastmoney",
    )
    trends = (data.get("data") or {}).get("trends") or []
    out = []
    for t in trends:
        p = t.split(",")
        out.append({"time": p[0][-5:] if p else "",
                    "price": _num(p[1]) if len(p) > 1 else None,
                    "volume": _num(p[2]) if len(p) > 2 else None})
    return out


def fetch_quote(code: str, market: str) -> dict:
    """单只实时报价。

    **必须带 fltt=2**：不带时东财返回 ×100 的整数（f170=189 表示 1.89%），
    直接当百分数用会把 1.89% 显示成 189%（血证）。
    """
    data = _get_json(
        "https://push2.eastmoney.com/api/qt/stock/get",
        {"secid": to_secid(code, market), "fltt": 2, "invt": 2,
         "fields": "f43,f44,f45,f46,f47,f48,f50,f57,f58,f60,f168,f169,f170,"
                   "f116,f117,f162,f167,f127,f128,f100,f102,f103"},
        "eastmoney",
    )
    d = data.get("data") or {}
    if not d:
        raise SourceError("eastmoney", "报价为空")

    return {
        "code": d.get("f57"), "name": d.get("f58"),
        "price": _num(d.get("f43")), "high": _num(d.get("f44")),
        "low": _num(d.get("f45")), "open": _num(d.get("f46")),
        "prev_close": _num(d.get("f60")),
        "volume": _num(d.get("f47")), "amount": _num(d.get("f48")),
        "volume_ratio": _num(d.get("f50")), "turnover": _num(d.get("f168")),
        "change": _num(d.get("f169")), "change_pct": _num(d.get("f170")),
        "pe": _num(d.get("f162")), "pb": _num(d.get("f167")),
        "market_cap": _num(d.get("f116")), "float_cap": _num(d.get("f117")),
        "industry": d.get("f127"), "region": d.get("f102"),
    }


# ---------- 全市场列表 ----------

# 沪深京 A 股（剔除 B 股、指数、基金）
FS_ALL_A = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"

# f12代码 f14名称 f2最新 f3涨跌幅 f4涨跌额 f5量 f6额 f7振幅 f8换手 f9市盈 f10量比
# f15高 f16低 f17开 f18昨收 f20总市值 f21流通市值 f23市净 f62主力净流入 f100行业
LIST_FIELDS = "f2,f3,f4,f5,f6,f7,f8,f9,f10,f12,f14,f15,f16,f17,f18,f20,f21,f23,f62,f100"


def fetch_market_list(page: int = 1, page_size: int = 100, fs: str = FS_ALL_A,
                      sort_field: str = "f3", ascending: bool = False) -> dict:
    data = _get_json(
        "https://push2.eastmoney.com/api/qt/clist/get",
        {"pn": page, "pz": page_size, "po": 0 if ascending else 1, "np": 1,
         "fltt": 2, "invt": 2, "fid": sort_field, "fs": fs, "fields": LIST_FIELDS},
        "eastmoney",
    )
    body = data.get("data") or {}
    diff = body.get("diff") or []
    if isinstance(diff, dict):
        diff = list(diff.values())
    rows = []
    for x in diff:
        rows.append({
            "code": x.get("f12"), "name": x.get("f14"),
            "price": _num(x.get("f2")), "change_pct": _num(x.get("f3")),
            "change": _num(x.get("f4")), "volume": _num(x.get("f5")),
            "amount": _num(x.get("f6")), "amplitude": _num(x.get("f7")),
            "turnover": _num(x.get("f8")), "pe": _num(x.get("f9")),
            "volume_ratio": _num(x.get("f10")), "high": _num(x.get("f15")),
            "low": _num(x.get("f16")), "open": _num(x.get("f17")),
            "prev_close": _num(x.get("f18")), "market_cap": _num(x.get("f20")),
            "float_cap": _num(x.get("f21")), "pb": _num(x.get("f23")),
            "main_inflow": _num(x.get("f62")), "industry": x.get("f100"),
        })
    return {"total": body.get("total") or 0, "page": page,
            "page_size": page_size, "rows": rows}


# 全市场快照缓存：选股扫描与情绪温度共用同一份快照。
# 理由不是"省请求"，而是**同屏并列的数字必须同源** —— 扫描筛出 5933 只、
# 情绪却按另一次拉取的 5000 只算，用户一眼就能看出对不上。
_SNAP: dict[str, Any] = {"ts": 0.0, "rows": None, "total": 0, "complete": False,
                         "source": None, "note": None}

# 东财 clist 单页硬上限 100（pz 传 500/6000 都只回 100 行）——
# 这一点踩过：按 500 翻 20 页只拿到 2000 只，而榜单默认按涨幅降序，
# 于是"全市场"其实是"涨幅前 2000"，涨跌家数被彻底算反。
PAGE_SIZE = 100
MAX_PAGES = 80


def _fetch_page(pn: int) -> tuple[int, list[dict]]:
    """单页拉取。按代码升序（fid=f12, po=0）保证翻页次序稳定，避免并发错位重漏。"""
    chunk = fetch_market_list(page=pn, page_size=PAGE_SIZE,
                              sort_field="f12", ascending=True)
    return pn, chunk["rows"]


def _all_from_eastmoney() -> tuple[list[dict], int]:
    from concurrent.futures import ThreadPoolExecutor

    first = fetch_market_list(page=1, page_size=PAGE_SIZE,
                              sort_field="f12", ascending=True)
    total = int(first["total"] or 0)
    rows: list[dict] = list(first["rows"])
    if total > PAGE_SIZE:
        pages = min(MAX_PAGES, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        with ThreadPoolExecutor(max_workers=8) as ex:
            for _pn, chunk in ex.map(_fetch_page, range(2, pages + 1)):
                rows.extend(chunk)
    return rows, total


# 新浪全市场（跨厂商兜底）。东财 clist 端点会按端点单独拒绝
# （stock/get 与 kline 仍正常），此时必须有第二条腿，否则整个平台变瞎子。
SINA_NODE = "hs_a"
_SINA_FIELDS = ("symbol,code,name,trade,pricechange,changepercent,settlement,"
                "open,high,low,volume,amount,per,pb,mktcap,nmc,turnoverratio")


def _sina_page(page: int, num: int = 100, node: str = SINA_NODE) -> list[dict]:
    try:
        r = _http_get(
            "https://vip.stock.finance.sina.com.cn/quotes_service/api/"
            "json_v2.php/Market_Center.getHQNodeData",
            {"page": page, "num": num, "sort": "symbol", "asc": 1,
             "node": node, "symbol": "", "_s_r_a": "page"},
        )
    except requests.RequestException as e:
        raise SourceError("sina", f"网络失败: {e}") from None
    if r.status_code != 200:
        raise SourceError("sina", f"HTTP {r.status_code}")
    try:
        data = r.json()
    except (json.JSONDecodeError, ValueError):
        r.encoding = "gbk"
        try:
            data = json.loads(r.text)
        except (json.JSONDecodeError, ValueError):
            raise SourceError("sina", "返回非 JSON（疑似拦截页）") from None
    if not isinstance(data, list):
        raise SourceError("sina", f"报文结构不符: {str(data)[:120]}")
    return data


def _sina_count() -> int:
    try:
        r = _http_get(
            "https://vip.stock.finance.sina.com.cn/quotes_service/api/"
            "json_v2.php/Market_Center.getHQNodeStockCount",
            {"node": SINA_NODE},
        )
        return int(str(r.text).strip().strip('"'))
    except Exception:
        return 0


def _sina_row(x: dict) -> dict:
    price = _num(x.get("trade"))
    pct = _num(x.get("changepercent"))
    # 停牌股新浪给 trade=0 / 涨跌 0，会污染涨跌家数 ⇒ 按"无有效报价"处理
    halted = price is None or price == 0
    return {
        "code": str(x.get("code") or "").strip(), "name": x.get("name"),
        "price": None if halted else price,
        "change_pct": None if halted else pct,
        "change": None if halted else _num(x.get("pricechange")),
        "volume": _num(x.get("volume")), "amount": _num(x.get("amount")),
        "amplitude": None, "turnover": _num(x.get("turnoverratio")),
        "pe": _num(x.get("per")), "volume_ratio": None,
        "high": _num(x.get("high")), "low": _num(x.get("low")),
        "open": _num(x.get("open")), "prev_close": _num(x.get("settlement")),
        "market_cap": _scale(_num(x.get("mktcap")), 1e4),
        "float_cap": _scale(_num(x.get("nmc")), 1e4),
        "pb": _num(x.get("pb")), "main_inflow": None, "industry": None,
    }


def _scale(v: float | None, k: float) -> float | None:
    return None if v is None else v * k


def _all_from_sina() -> tuple[list[dict], int]:
    from concurrent.futures import ThreadPoolExecutor

    total = _sina_count()
    pages = min(MAX_PAGES, (total + 99) // 100) if total else MAX_PAGES
    with ThreadPoolExecutor(max_workers=8) as ex:
        chunks = list(ex.map(_sina_page, range(1, pages + 1)))
    rows = [_sina_row(x) for chunk in chunks for x in chunk]
    return rows, total or len(rows)


def fetch_all_a_shares(max_rows: int = 8000, ttl_seconds: float = 45.0) -> list[dict]:
    """拉全市场（沪深京 A 股，含停牌）。进程内 ttl 秒内复用同一份快照。

    回退链：东财 clist → 新浪 hq_node。谁给的全就用谁，并记下来源。
    完整性可见：实取 < 源报 total 时 complete=False，调用方必须告诉用户，
    不许把残缺样本当成"全市场"。
    """
    import time

    now = time.time()
    cached = _SNAP.get("rows")
    if cached is not None and now - float(_SNAP.get("ts") or 0.0) < ttl_seconds:
        return list(cached)

    errors: list[str] = []
    rows: list[dict] = []
    total = 0
    source = "eastmoney"
    note = None

    try:
        rows, total = _all_from_eastmoney()
    except SourceError as e:
        errors.append(str(e))

    # 东财拿得不全（端点被拒/限流）⇒ 换新浪；新浪更全就用新浪
    if not rows or (total and len(rows) < total * 0.95):
        try:
            sina_rows, sina_total = _all_from_sina()
        except SourceError as e:
            errors.append(str(e))
            sina_rows, sina_total = [], 0
        if len(sina_rows) > len(rows):
            rows, total, source = sina_rows, sina_total, "sina"
            note = ("东财列表端点不可用或不完整，已切换新浪全市场；"
                    "该源不含量比/主力净流入/行业，相关筛选条件本次不参与筛选（结果页逐条标注）")

    if not rows:
        raise SourceError("all", "；".join(errors) or "全市场快照为空")

    dedup: dict[str, dict] = {}
    for r in rows:
        code = r.get("code")
        if code and code not in dedup:
            dedup[code] = r
    out = list(dedup.values())[:max_rows]

    _SNAP.update(ts=time.time(), rows=list(out), total=total or len(out),
                 complete=bool(total) and len(out) >= total, source=source,
                 note=note)
    return out


def snapshot_info() -> dict:
    """快照元信息：源报总数 / 实取只数 / 是否完整 / 来源 / 距今秒数。"""
    import time

    rows = _SNAP.get("rows")
    if rows is None:
        return {"total": 0, "fetched": 0, "complete": False,
                "age_seconds": None, "missing": 0, "source": None, "note": None}
    total = int(_SNAP.get("total") or 0)
    return {
        "total": total, "fetched": len(rows),
        "complete": bool(_SNAP.get("complete")),
        "age_seconds": round(time.time() - float(_SNAP.get("ts") or 0.0), 1),
        "missing": max(0, total - len(rows)),
        "source": _SNAP.get("source"), "note": _SNAP.get("note"),
    }


def snapshot_age_seconds() -> float | None:
    """快照距今秒数；没拉过则 None（前端据此显示"数据 X 秒前"）。"""
    return snapshot_info()["age_seconds"]


# ---------- 指数 ----------

INDEX_SECIDS = {
    "上证指数": "1.000001", "深证成指": "0.399001", "创业板指": "0.399006",
    "科创50": "1.000688", "中证500": "0.399905", "沪深300": "1.000300",
}


def fetch_indices() -> list[dict]:
    data = _get_json(
        "https://push2.eastmoney.com/api/qt/ulist.np/get",
        {"fltt": 2, "invt": 2, "fields": "f1,f2,f3,f4,f6,f12,f13,f14",
         "secids": ",".join(INDEX_SECIDS.values())},
        "eastmoney",
    )
    out = []
    for x in (data.get("data") or {}).get("diff") or []:
        out.append({"code": x.get("f12"), "name": x.get("f14"),
                    "price": _num(x.get("f2")), "change_pct": _num(x.get("f3")),
                    "change": _num(x.get("f4")), "amount": _num(x.get("f6"))})
    return out


# ---------- 板块 ----------

def _sectors_eastmoney(kind: str, limit: int) -> list[dict]:
    fs = "m:90+t:2" if kind == "industry" else "m:90+t:3"
    data = _get_json(
        "https://push2.eastmoney.com/api/qt/clist/get",
        {"pn": 1, "pz": limit, "po": 1, "np": 1, "fltt": 2, "invt": 2, "fid": "f3",
         "fs": fs, "fields": "f2,f3,f12,f14,f62,f104,f105,f128,f140,f136"},
        "eastmoney",
    )
    out = []
    for x in (data.get("data") or {}).get("diff") or []:
        out.append({"code": x.get("f12"), "name": x.get("f14"),
                    "change_pct": _num(x.get("f3")),
                    "main_inflow": _num(x.get("f62")),
                    "up_count": _num(x.get("f104")),
                    "down_count": _num(x.get("f105")),
                    "leader": x.get("f128"),
                    "leader_pct": _num(x.get("f136")),
                    "count": None})
    return out


def _sectors_sina(kind: str) -> list[dict]:
    """新浪板块（兜底）。字段：code,name,count,avgprice,change,percent,vol,amount,
    leader_code,leader_pct,leader_price,leader_change,leader_name"""
    if kind == "industry":
        url, params = ("https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php", {})
    else:
        url, params = ("https://vip.stock.finance.sina.com.cn/q/view/newFLJK.php",
                       {"param": "class"})
    try:
        r = _http_get(url, params)
    except requests.RequestException as e:
        raise SourceError("sina", f"网络失败: {e}") from None
    if r.status_code != 200:
        raise SourceError("sina", f"HTTP {r.status_code}")
    r.encoding = "gbk"
    m = re.search(r"=\s*(\{.*\})", r.text, re.S)
    if not m:
        raise SourceError("sina", "板块报文结构不符（未找到 JSON 体）")
    try:
        raw = json.loads(m.group(1))
    except (json.JSONDecodeError, ValueError):
        raise SourceError("sina", "板块报文非 JSON（疑似拦截页）") from None
    out = []
    for v in raw.values():
        p = str(v).split(",")
        if len(p) < 13:
            continue
        out.append({"code": p[0], "name": p[1], "change_pct": _num(p[5]),
                    "main_inflow": None, "up_count": None, "down_count": None,
                    "leader": p[12].strip('"'), "leader_pct": _num(p[9]),
                    "count": _num(p[2]), "amount": _num(p[7])})
    return out


def sectors_block(kind: str = "industry", limit: int = 30) -> dict:
    """板块（东财 → 新浪 兜底），**带来源**。

    返回 {"rows": [...], "source": "eastmoney"|"sina", "note": str|None}。

    为什么必须回传 source：兜底到新浪时 up_count/down_count/main_inflow 全是 None，
    界面上会显示一串"—"，如果不写明"已切新浪、该源不提供这些字段"，
    用户只会以为平台坏了。来源不可见 = 用户无法判断这份数据能信到什么程度。
    """
    errs = []
    try:
        rows = _sectors_eastmoney(kind, limit)
        if rows:
            return {"rows": rows, "source": "eastmoney", "note": None}
        errs.append("[eastmoney] 板块空行集")
    except SourceError as e:
        errs.append(str(e))
    try:
        rows = _sectors_sina(kind)
    except SourceError as e:
        errs.append(str(e))
        raise SourceError("all", "；".join(errs)) from None
    rows.sort(key=lambda r: (r.get("change_pct") is None,
                             -(r.get("change_pct") or 0)))
    return {"rows": rows[:limit], "source": "sina",
            "note": "东财板块端点不可用，已切新浪；该源不提供主力净流入与涨跌家数"}


def fetch_sectors(kind: str = "industry", limit: int = 30) -> list[dict]:
    """只要行集的薄壳（保持旧调用方兼容）。要来源请用 sectors_block。"""
    return sectors_block(kind, limit)["rows"]


# ---------- 基金 ----------

def _funds_eastmoney(limit: int, sort_field: str) -> list[dict]:
    data = _get_json(
        "https://push2.eastmoney.com/api/qt/clist/get",
        {"pn": 1, "pz": limit, "po": 1, "np": 1, "fltt": 2, "invt": 2,
         "fid": sort_field, "fs": "b:MK0021,b:MK0022,b:MK0023,b:MK0024",
         "fields": "f2,f3,f4,f5,f6,f12,f14,f15,f16,f17,f18"},
        "eastmoney",
    )
    out = []
    for x in (data.get("data") or {}).get("diff") or []:
        out.append({"code": x.get("f12"), "name": x.get("f14"),
                    "price": _num(x.get("f2")), "change_pct": _num(x.get("f3")),
                    "change": _num(x.get("f4")), "volume": _num(x.get("f5")),
                    "amount": _num(x.get("f6")), "high": _num(x.get("f15")),
                    "low": _num(x.get("f16"))})
    return out


def _funds_sina(limit: int) -> list[dict]:
    """新浪 ETF/LOF（兜底）。新浪不支持服务端排序，拉全量后本地排。"""
    from concurrent.futures import ThreadPoolExecutor

    def fetch_node(node: str) -> list[dict]:
        with ThreadPoolExecutor(max_workers=6) as ex:
            chunks = list(ex.map(lambda pn: _sina_page(pn, 100, node),
                                 range(1, 16)))
        return [x for c in chunks for x in c if isinstance(c, list)]

    rows: list[dict] = []
    for node in ("etf_hq_fund", "lof_hq_fund"):
        try:
            rows.extend(fetch_node(node))
        except SourceError:
            continue
    out = []
    for x in rows:
        price = _num(x.get("trade"))
        if not price:
            continue
        out.append({"code": x.get("code"), "name": x.get("name"),
                    "price": price, "change_pct": _num(x.get("changepercent")),
                    "change": _num(x.get("pricechange")), "volume": _num(x.get("volume")),
                    "amount": _num(x.get("amount")), "high": _num(x.get("high")),
                    "low": _num(x.get("low"))})
    out.sort(key=lambda r: (r.get("change_pct") is None, -(r.get("change_pct") or 0)))
    return out[:limit]


def funds_block(limit: int = 50, sort_field: str = "f3") -> dict:
    """场内 ETF/LOF（东财 → 新浪 兜底），**带来源**。形状同 sectors_block。"""
    errs = []
    try:
        rows = _funds_eastmoney(limit, sort_field)
        if rows:
            return {"rows": rows, "source": "eastmoney", "note": None}
        errs.append("[eastmoney] 基金空行集")
    except SourceError as e:
        errs.append(str(e))
    try:
        return {"rows": _funds_sina(limit), "source": "sina",
                "note": "东财基金端点不可用，已切新浪；该源不提供量比/换手率"}
    except SourceError as e:
        errs.append(str(e))
        raise SourceError("all", "；".join(errs)) from None


def fetch_funds(limit: int = 50, sort_field: str = "f3") -> list[dict]:
    """只要行集的薄壳（保持旧调用方兼容）。要来源请用 funds_block。"""
    return funds_block(limit, sort_field)["rows"]


# ---------- 资金流 ----------

def fetch_money_flow(secids: list[str]) -> list[dict]:
    data = _get_json(
        "https://push2.eastmoney.com/api/qt/ulist.np/get",
        {"fltt": 2, "invt": 2, "fields": "f12,f14,f2,f3,f62,f184",
         "secids": ",".join(secids)},
        "eastmoney",
    )
    out = []
    for x in (data.get("data") or {}).get("diff") or []:
        out.append({"code": x.get("f12"), "name": x.get("f14"),
                    "price": _num(x.get("f2")), "change_pct": _num(x.get("f3")),
                    "main_inflow": _num(x.get("f62")),
                    "inflow_ratio": _num(x.get("f184"))})
    return out


# ---------- 批量报价（自选池用：一次请求，避免逐只拉导致同屏数字不同步）----------

_QUOTE_FIELDS = ("f2,f3,f4,f5,f6,f8,f9,f12,f14,f15,f16,f17,f18,"
                 "f20,f21,f23,f10,f62")


def fetch_quotes(codes: list[str]) -> dict:
    """批量报价。codes 为 6 位代码（自动推断市场）。

    返回 {"rows": [...], "missing": [未返回的代码]}。
    missing 必须回传：源少给一只不能被静默吞掉，否则用户会以为该股无行情。
    """
    secids: list[str] = []
    requested: list[str] = []
    for raw in codes:
        try:
            code, market = parse_symbol(raw)
        except ValueError:
            continue
        secids.append(to_secid(code, market))
        requested.append(code)
    if not secids:
        return {"rows": [], "missing": list(codes)}

    data = _get_json(
        "https://push2.eastmoney.com/api/qt/ulist.np/get",
        {"fltt": 2, "invt": 2, "fields": _QUOTE_FIELDS, "secids": ",".join(secids)},
        "eastmoney",
    )
    diff = (data.get("data") or {}).get("diff") or []
    if isinstance(diff, dict):
        diff = list(diff.values())

    def px(v):
        x = _num(v)
        return None if x is None else round(x, 3)

    rows = []
    for x in diff:
        code = x.get("f12")
        rows.append({
            "code": code, "name": x.get("f14"),
            "price": px(x.get("f2")), "change_pct": _num(x.get("f3")),
            "change": px(x.get("f4")), "volume": _num(x.get("f5")),
            "amount": _num(x.get("f6")), "turnover": _num(x.get("f8")),
            "pe": _num(x.get("f9")), "high": px(x.get("f15")),
            "low": px(x.get("f16")), "open": px(x.get("f17")),
            "prev_close": px(x.get("f18")), "market_cap": _num(x.get("f20")),
            "float_cap": _num(x.get("f21")), "pb": _num(x.get("f23")),
            "volume_ratio": _num(x.get("f10")), "main_inflow": _num(x.get("f62")),
        })
    got = {r["code"] for r in rows}
    missing = [c for c in requested if c not in got]
    return {"rows": rows, "missing": missing}
