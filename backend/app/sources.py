"""行情源：东财为主、腾讯兜底。解析层隔离，任一源失败不污染另一源。

铁律：字段取不到就是 NULL 绝不补 0；源报错带源名与原因，不伪装空数据；
HTTP 200 但非 JSON（WAF 拦截页）按源故障处理。
"""
from __future__ import annotations

import json
import re
import time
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


def _clean_name(name: Any) -> str | None:
    """去掉东财名称里的**对齐用空格**。

    东财 `f14` 会把三位/四字股票名用空格补齐（实测 `000858` 回 `"五 粮 液"`），
    直接上屏就是"五 粮 液"，看着像排版坏了。A 股与基金名称里没有合法的
    半角空格，所以整串去空格是安全的 —— 但只对中文名称做，保留英文缩写间的空格。
    """
    if not name:
        return None
    s = str(name).strip()
    if not s:
        return None
    if any("\u4e00" <= ch <= "\u9fff" for ch in s):
        return s.replace(" ", "").replace("\u3000", "")
    return s


def market_of_code(code: str) -> str:
    """按 6 位代码推断所属市场 —— **直接委托 `parse_symbol`，不另写一份规则**。

    🔴 为什么必须有：全市场快照（东财 clist / 新浪 hq_node）都**不回市场字段**，
    下游若默认 `sh`，平安银行 000001 就会变成 `sh000001` —— 用户点进去看到的是
    上证指数（血证 2026-12-06，与日K缓存那次是同一类错误的不同落点）。

    🔴 为什么是委托而不是复制：本函数早先自己写了一份前缀表，结果漏了「5 开头
    是上海」（ETF 510300 被判成 sz）—— 同一天里 `parse_symbol` 是对的、
    这个函数是错的，两个真相。测试里 `test_market_of_code_matches_parse_symbol`
    用同一张对照表钉死两者一致。
    """
    return parse_symbol((code or "").strip())[1]


def market_of_fund_code(code: str) -> str | None:
    """场内基金代码 → `sh` / `sz`；**不在场内就回 None**（即场外）。

    🔴 为什么不能复用 `market_of_code`：那个函数默认落在 `sz`，
    而 5 开头的 ETF（510300）在**上海**。基金代码段是硬规则，与股票前缀不同。
    名录（fundcode_search）把场内 ETF/LOF 与场外基金混在一张表里，
    所以这一层判定必须是**唯一入口**，前端不再自己猜 —— 猜错就是
    "点进 510300 却去查了 pingzhongdata 拿不到净值"。
    """
    c = (code or "").strip()
    if c.startswith("159"):
        return "sz"
    if c.startswith(("50", "51", "52", "56", "58")):
        return "sh"
    if c.startswith(("16", "18")):
        return "sz"
    return None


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
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            call_kw = dict(kw)
            if attempt > 0:
                hdrs = dict(call_kw.get("headers") or {})
                hdrs["Connection"] = "close"
                call_kw["headers"] = hdrs
            return _session.get(url, params=params, **call_kw)
        except (requests.ConnectionError, requests.Timeout) as e:
            last_exc = e
            if attempt < 2:
                time.sleep(0.25 * (attempt + 1))
                continue
            raise
    raise last_exc  # pragma: no cover


def _get_json_any(url: str, params: dict, source: str, **kw: Any):
    """取 JSON 并完成"传输层 + 拦截页"两道判定，**不限定顶层是对象还是数组**。

    为什么要拆出来：新浪日K接口（getKLineData）顶层是**数组**，早先只有
    `_get_json` 强制 isinstance(dict)，数组会被判成"报文结构不符" ⇒ 新浪这个
    最后一道兜底永远用不上（血证 2026-12-06：补完新浪当日测试，
    `fetch_sina_kline` 直接报 `[sina] 报文结构不符: [{'day': ...`）。
    WAF 判定必须两条路共用：返回 HTML 拦截页时要报"疑似拦截页"而不是"空数据"。
    """
    try:
        r = _http_get(url, params, **kw)
    except requests.RequestException as e:
        raise SourceError(source, f"网络失败: {e}") from None
    if r.status_code != 200:
        raise SourceError(source, f"HTTP {r.status_code}")
    try:
        return r.json()
    except (json.JSONDecodeError, ValueError):
        raise SourceError(source, "返回非 JSON（疑似拦截页），按源故障处理") from None


def _get_json(url: str, params: dict, source: str, **kw: Any) -> dict:
    data = _get_json_any(url, params, source, **kw)
    if not isinstance(data, dict):
        raise SourceError(source, f"报文结构不符: {str(data)[:120]}")
    return data


#: 东财数据中心「没有数据」时的原文。它和真故障一样都是 `success=false`，
#: 只能靠 message 区分 —— 这是实测出来的，不是猜的：
#: 非两融标的（603999）回 `{"success": false, "message": "返回数据为空"}`，
#: 而报表名写错回 `{"success": false, "message": "报表配置不存在,RPT_NOT_EXIST"}`。
_EMPTY_MESSAGES = ("返回数据为空", "暂无数据")


def _datacenter_rows(data: dict, source: str) -> list[dict]:
    """东财数据中心报文 → 行列表，并把「源方拒绝」与「本来就没有」分开。

    🔴 为什么不能只看 `result.data` 是不是空：源对**非两融标的**、**从未发过
    预告**的公司都回 `success=false` + `返回数据为空`。把它当故障，用户会看到
    「取数失败」而不是「这只票没有两融」；反过来不校验 `success`，报表配置
    写错、参数非法也会被静默读成「本来就没有」——两种错都很贵。
    """
    if data.get("success") is False:
        msg = str(data.get("message") or "").strip()
        if msg not in _EMPTY_MESSAGES:
            raise SourceError(source, f"数据中心拒绝：{msg or '未给原因'}")
        return []
    result = data.get("result") or {}
    rows = result.get("data") or [] if isinstance(result, dict) else []
    return [r for r in rows if isinstance(r, dict)]


# ---------- 代码解析 / 统一标的模型 ----------

#: 标的类别。**这是全平台的统一口径**，选股、选基、组合、自选、搜索都认它。
KIND_STOCK = "stock"
KIND_ETF = "etf"
KIND_LOF = "lof"
KIND_INDEX = "index"
KIND_FUND_OTC = "fund_otc"

#: 场外基金的"市场"代号。刻意不用 sh/sz —— 场外基金没有交易所，
#: 借一个不存在的市场名当命名空间，才能让 `of000001`（华夏成长混合）
#: 与 `sz000001`（平安银行）、`sh000001`（上证指数）三者互不覆盖。
MARKET_OTC = "of"


@dataclass(frozen=True)
class Instrument:
    """一个可唯一标识的标的。

    为什么要有这个类型：本项目里"6 位代码"根本不唯一 ——
    000001 同时是上证指数(sh)、平安银行(sz)、华夏成长混合(of)。
    过去只用 (code, market) 靠 market 区分，一旦有人拿 code 单独当键
    就会互相覆盖（血证：K线缓存把上证和平安银行存成一条）。
    有了 Instrument，任何跨模块传递都必须带上 market，编译器/测试能盯住。
    """
    code: str
    market: str
    kind: str

    @property
    def key(self) -> str:
        """规范化唯一键：sh600519 / sz000001 / of000001。"""
        return f"{self.market}{self.code}"

    @property
    def is_fund(self) -> bool:
        return self.kind in (KIND_ETF, KIND_LOF, KIND_FUND_OTC)

    @property
    def is_on_exchange(self) -> bool:
        """是否有交易所行情（场外基金没有，只有日终净值）。"""
        return self.market in ("sh", "sz", "bj")


def classify_kind(code: str, market: str) -> str:
    """按代码段判类别。**判不准的一律当股票**，宁可保守也不虚构类别。

    指数的判定边界（早先这里写"指数无法从代码段推断"，是错的 —— 只能说不完全能，
    但这两个区段是**无歧义**的）：
      - `sh000xxx` 全是沪市指数（000001 上证综指、000300 沪深300、000905 中证500）；
        沪市没有 000 开头的股票（个股是 600/601/603/605/688/689）。
      - `sz399xxx` 全是深市指数（399001 深证成指、399006 创业板指）。
    这两条不加的后果很具体：搜索 `sh000001` 时结果标"股票"，用户以为是某只票；
    自选池里上证指数也挂在"股票"分组 —— 类别字段错了，界面就会说错话。
    """
    if market == MARKET_OTC:
        return KIND_FUND_OTC
    if market == "sh":
        if code.startswith("000"):
            return KIND_INDEX
        # 51x/56x/58x = 沪市 ETF（510300 沪深300ETF、588000 科创50ETF）
        if code.startswith(("51", "56", "58")):
            return KIND_ETF
        # 50x = 沪市 LOF（500/501/502/505/506）
        if code.startswith(("50", "52")):
            return KIND_LOF
    if market == "sz":
        if code.startswith("399"):
            return KIND_INDEX
        # 159 = 深市 ETF
        if code.startswith("159"):
            return KIND_ETF
        # 16x/18x = 深市 LOF
        if code.startswith(("16", "18")):
            return KIND_LOF
    return KIND_STOCK


def parse_instrument(raw: str) -> Instrument:
    """解析成 Instrument。支持 `of000001`（场外基金）、`sh600519`、`510300`。"""
    s = raw.strip().lower()
    m = re.fullmatch(r"(of|sh|sz|bj)?(\d{6})", s)
    if not m:
        raise ValueError(
            f"无法识别的代码: {raw!r}（支持 6 位数字，或 sh/sz/bj 交易所前缀，"
            f"或 of 前缀表示场外基金，如 of000001）"
        )
    pfx, code = m.group(1), m.group(2)
    if pfx == MARKET_OTC:
        # 场外基金只认显式前缀 —— 绝不能让 `000001` 默认落成场外基金，
        # 那会把"平安银行"变成"华夏成长混合"，是最坏的一类静默错误。
        return Instrument(code, MARKET_OTC, KIND_FUND_OTC)
    _, market = parse_symbol(f"{pfx}{code}" if pfx else code)
    return Instrument(code, market, classify_kind(code, market))


def parse_symbol(raw: str) -> tuple[str, str]:
    """'sh600519'/'600519'/'sz000001'/'510300'/'of000001' -> (code, market)。

    不认识就报错，不猜。
    """
    s = raw.strip().lower()
    m = re.fullmatch(r"(of|sh|sz|bj)?(\d{6})", s)
    if not m:
        raise ValueError(
            f"无法识别的代码: {raw!r}（支持 6 位数字、sh/sz/bj 交易所前缀，"
            f"或 of 前缀表示场外基金）"
        )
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
    raise ValueError(f"无法推断市场前缀: {code}（请带 sh/sz/bj 或 of 前缀）")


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
    """日K：东财 → 腾讯 → 新浪（带健康度自动择优与熔断路由 + DuckDB 快照兜底）。"""
    from . import resilience
    errors = []
    ordered = [
        ("eastmoney", lambda: fetch_eastmoney(code, market, limit)),
        ("tencent", lambda: fetch_tencent(code, market, limit)),
        ("sina", lambda: fetch_sina_kline(code, market, limit)),
    ]
    ck = f"kline:{market}{code}:{limit}"
    for name, fn in ordered:
        t0 = time.perf_counter()
        try:
            rows = fn()
            resilience.record_success(name, (time.perf_counter() - t0) * 1000.0)
            resilience.cache_save(ck, [r.__dict__ for r in rows], name)
            return rows, name
        except SourceError as e:
            resilience.record_failure(name, str(e))
            errors.append(str(e))
    cached = resilience.cache_load(ck)
    if cached and isinstance(cached[0], list) and cached[0]:
        return [KlineRow(**x) for x in cached[0] if isinstance(x, dict)], str(cached[1] or "eastmoney")
    raise SourceError("all", "；".join(errors))


# ---------- 分时 ----------

def _minute_eastmoney(code: str, market: str) -> list[dict]:
    """东财分时。`f51`时间 `f53`价 `f56`量（手）`f58`均价。"""
    data = _get_json(
        "https://push2.eastmoney.com/api/qt/stock/trends2/get",
        {"secid": to_secid(code, market), "fields1": "f1",
         "fields2": "f51,f53,f56,f58", "iscr": 0, "ndays": 1},
        "eastmoney",
    )
    trends = (data.get("data") or {}).get("trends") or []
    out = []
    for t in trends:
        p = t.split(",")
        if len(p) < 3:
            continue
        out.append({"date": p[0][:10] or None, "time": p[0][-5:],
                    "price": _num(p[1]), "volume": _num(p[2]),
                    "avg": _num(p[3]) if len(p) > 3 else None})
    return out


def _minute_tencent(code: str, market: str) -> list[dict]:
    """腾讯分时。报文 `"0930 1489.88 726 108165288.00"` = 时刻/价/累计量(手)/累计额。

    量必须**差分**成每分钟增量 —— 直接上屏会让成交量柱子一路单调变高，
    看起来像"尾盘放天量"。均价用累计额÷累计股数，源里没有单独字段。
    """
    sym = f"{market}{code}"
    data = _get_json(
        "https://web.ifzq.gtimg.cn/appstock/app/minute/query",
        {"code": sym}, "tencent",
        headers={"Referer": "https://gu.qq.com/"},
    )
    node = ((data.get("data") or {}).get(sym) or {}).get("data") or {}
    rows = node.get("data") or []
    day = node.get("date")
    day = f"{day[:4]}-{day[4:6]}-{day[6:8]}" if isinstance(day, str) and len(day) == 8 else None
    out = []
    prev_vol = 0.0
    cum_amount = 0.0
    for line in rows:
        p = str(line).split()
        if len(p) < 3:
            continue
        cum_vol = _num(p[2])
        amt = _num(p[3]) if len(p) > 3 else None
        if amt is not None:
            cum_amount = amt
        vol = None if cum_vol is None else max(0.0, cum_vol - prev_vol)
        if cum_vol is not None:
            prev_vol = max(prev_vol, cum_vol)
        # 一手 = 100 股，均价 = 累计成交额 / 累计成交股数
        avg = round(cum_amount / (cum_vol * 100), 4) if cum_vol and cum_amount else None
        out.append({"date": day, "time": f"{p[0][:2]}:{p[0][2:]}",
                    "price": _num(p[1]), "volume": vol, "avg": avg})
    return out


def _minute_sina(code: str, market: str) -> list[dict]:
    """新浪分时。量给的是**股**，统一折成手与另两家对齐。"""
    data = _get_json_any(
        "https://quotes.sina.cn/cn/api/openapi.php/CN_MinlineService.getMinlineData",
        {"symbol": f"{market}{code}", "scale": 1, "dpc": 1}, "sina",
    )
    block = (data.get("result") or {}) if isinstance(data, dict) else {}
    rows = block.get("data") or []
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        v = _num(r.get("v"))
        m = str(r.get("m") or "")
        out.append({"date": None, "time": m[:5],
                    "price": _num(r.get("p")),
                    "volume": None if v is None else round(v / 100, 2),
                    "avg": _num(r.get("avg_p"))})
    return out


def fetch_minute(code: str, market: str) -> tuple[list[dict], str]:
    """当日分时：东财 → 腾讯 → 新浪（带健康度自动择优 + DuckDB 快照兜底）。"""
    from . import resilience
    errors = []
    ordered = [
        ("eastmoney", lambda: _minute_eastmoney(code, market)),
        ("tencent", lambda: _minute_tencent(code, market)),
        ("sina", lambda: _minute_sina(code, market)),
    ]
    ck = f"minute:{market}{code}"
    for name, fn in ordered:
        t0 = time.perf_counter()
        try:
            rows = fn()
        except SourceError as e:
            resilience.record_failure(name, str(e))
            errors.append(str(e))
            continue
        if rows:
            resilience.record_success(name, (time.perf_counter() - t0) * 1000.0)
            resilience.cache_save(ck, rows, name)
            return rows, name
        resilience.record_failure(name, "分时为空")
        errors.append(f"[{name}] 分时为空")
    cached = resilience.cache_load(ck)
    if cached and isinstance(cached[0], list) and cached[0]:
        return cached[0], str(cached[1] or "eastmoney")
    raise SourceError("all", "；".join(errors))


def fetch_quote_sina(code: str, market: str) -> dict:
    """新浪实时报价 —— 东财 push2 被拒时的兜底。

    为什么必须补：2026-12-06 实测东财 `push2` 与 `push2his` 同时段
    RemoteDisconnected，此时个股页/基金页**连名称都拿不到**（界面显示
    `sh510300` 这种代码串），用户以为平台只支持股票不支持基金。
    报价是最高频的调用，不能只有一家。

    注意：新浪返回 **GBK** 编码 + `var hq_str_xxx="..."` 文本，不是 JSON。
    """
    sym = f"{market}{code}"
    r = _http_get(
        "https://hq.sinajs.cn/",
        {"list": sym},
        timeout=8,
        headers={"Referer": "https://finance.sina.com.cn/"},
    )
    if r.status_code != 200:
        raise SourceError("sina", f"HTTP {r.status_code}")
    text = r.content.decode("gbk", errors="replace")
    m = re.search(r'"([^"]*)"', text)
    if not m or not m.group(1):
        raise SourceError("sina", "报价为空")
    p = m.group(1).split(",")
    if len(p) < 10:
        raise SourceError("sina", f"字段不足({len(p)})")

    def g(i):
        return _num(p[i]) if len(p) > i else None

    price, prev = g(3), g(2)
    change = None if price is None or prev is None else round(price - prev, 3)
    # 涨跌幅保留 2 位：源给的是原始浮点，直接上屏会出现 1.8855218855218854%
    pct = None if change is None or not prev else round(change / prev * 100, 2)
    return {
        "code": code, "name": _clean_name(p[0]),
        "price": price, "high": g(4), "low": g(5), "open": g(1),
        "prev_close": prev,
        "volume": g(8), "amount": g(9),
        # 该源不提供这些 —— 缺失就是缺失，不补 0
        "volume_ratio": None, "turnover": None,
        "change": change, "change_pct": pct,
        "pe": None, "pb": None, "market_cap": None, "float_cap": None,
        "industry": None, "region": None,
    }


def fetch_quote(code: str, market: str) -> dict:
    """单只实时报价：东财 → 新浪。

    **东财必须带 fltt=2**：不带时返回 ×100 的整数（f170=189 表示 1.89%），
    直接当百分数用会把 1.89% 显示成 189%（血证）。
    """
    try:
        return _fetch_quote_em(code, market)
    except SourceError as e1:
        try:
            q = fetch_quote_sina(code, market)
            q["source"] = "sina"
            q["note"] = f"东财报价不可用（{e1}），已切新浪；量比/换手/PE 不提供"
            return q
        except SourceError as e2:
            raise SourceError("all", f"{e1}；{e2}") from None


#: 名称/行业的内存缓存：`{secid: {"name":…, "industry":…, "at": ts}}`。
#: 为什么必须有：东财 `stock/get` 与 `ulist.np/get` 是**不同端点**，
#: 2026-12-06 实测 `stock/get` 整段 RemoteDisconnected 时 `ulist` 仍可用 ——
#: 而行业暴露、组合行业桶、个股页"所属行业"都依赖它。缓存 10 分钟，
#: 让一次组合评估里 N 只票只打一次批量接口。
_META_CACHE: dict[str, dict] = {}
_META_TTL = 600


def fetch_meta_batch(items: list[tuple[str, str]]) -> dict[str, dict]:
    """批量取「名称 + 所属行业」。`items` 为 `[(code, market)]`，返回 `{key: {…}}`。

    数据源用东财 `ulist.np/get`（一次可传上百个 secid），**不用 `stock/get`**：
    后者是单只接口且更容易被拒（东财按端点拒绝，不是按 host）。
    取不到就返回空 dict —— 调用方据此把行业标"未知"，绝不编造。
    """
    out: dict[str, dict] = {}
    todo: list[tuple[str, str]] = []
    now = time.time()
    for code, market in items:
        if market not in ("sh", "sz", "bj"):
            continue
        sid = to_secid(code, market)
        c = _META_CACHE.get(sid)
        if c and now - c.get("at", 0) < _META_TTL:
            out[f"{market}{code}"] = {k: v for k, v in c.items() if k != "at"}
        else:
            todo.append((code, market))
    if not todo:
        return out
    secids = ",".join(to_secid(c, m) for c, m in todo[:100])
    try:
        data = _get_json(
            "https://push2.eastmoney.com/api/qt/ulist.np/get",
            {"fltt": 2, "secids": secids, "fields": "f12,f14,f100"},
            "eastmoney",
        )
    except SourceError:
        return out
    diff = ((data.get("data") or {}).get("diff")) or []
    # 有的版本回 list，有的回 {"0": {...}} —— 两种都接住
    rows = list(diff.values()) if isinstance(diff, dict) else diff
    by_code = {}
    for r in rows:
        code = str(r.get("f12") or "")
        if code:
            by_code[code] = {"name": _clean_name(r.get("f14")),
                             "industry": (r.get("f100") or None) or None}
    for code, market in todo:
        meta = by_code.get(code)
        if not meta:
            continue
        _META_CACHE[to_secid(code, market)] = {**meta, "at": now}
        out[f"{market}{code}"] = meta
    return out


def _fetch_quote_em(code: str, market: str) -> dict:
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
        "code": d.get("f57"), "name": _clean_name(d.get("f58")),
        "price": _num(d.get("f43")), "high": _num(d.get("f44")),
        "low": _num(d.get("f45")), "open": _num(d.get("f46")),
        "prev_close": _num(d.get("f60")),
        "volume": _num(d.get("f47")), "amount": _num(d.get("f48")),
        "volume_ratio": _num(d.get("f50")), "turnover": _num(d.get("f168")),
        "change": _num(d.get("f169")), "change_pct": _num(d.get("f170")),
        "pe": _num(d.get("f162")), "pb": _num(d.get("f167")),
        "market_cap": _num(d.get("f116")), "float_cap": _num(d.get("f117")),
        "industry": d.get("f127"), "region": d.get("f102"),
        "source": "eastmoney", "note": None,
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
            "market": market_of_code(str(x.get("f12") or "")),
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
    sym = str(x.get("symbol") or "").strip().lower()
    code = str(x.get("code") or "").strip()
    return {
        "code": code, "name": x.get("name"),
        "market": sym[:2] if sym[:2] in ("sh", "sz", "bj") else market_of_code(code),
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


def _indices_eastmoney() -> list[dict]:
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


def _indices_tencent() -> list[dict]:
    """腾讯指数报价（兜底）。GBK 文本 `v_sh000001="1~上证指数~000001~…"`。

    字段下标固定：1 名称、2 代码、3 现价、31 涨跌额、32 涨跌幅%、37 成交额（万元）。
    东财 `push2` 与 `push2his` 会同时段 RemoteDisconnected，只挂一家时整个总览页
    顶部的指数条直接消失（`indices: null`），用户以为平台坏了。
    """
    syms = ",".join(
        ("sh" if secid.startswith("1.") else "sz") + secid.split(".", 1)[1]
        for secid in INDEX_SECIDS.values()
    )
    r = _http_get("https://qt.gtimg.cn/", {"q": syms}, timeout=8)
    if r.status_code != 200:
        raise SourceError("tencent", f"HTTP {r.status_code}")
    text = r.content.decode("gbk", errors="replace")
    out = []
    for line in text.split(";"):
        if "=" not in line or '"' not in line:
            continue
        body = line.split('="', 1)[1].rstrip('"')
        p = body.split("~")
        if len(p) < 38:
            continue
        out.append({"code": p[2], "name": p[1],
                    "price": _num(p[3]), "change_pct": _num(p[32]),
                    "change": _num(p[31]),
                    # 源给的是万元，统一折成元（东财给元）
                    "amount": None if _num(p[37]) is None else _num(p[37]) * 1e4})
    return out


def fetch_indices() -> tuple[list[dict], str]:
    """六大指数：东财 → 腾讯。返回 (行集, 源名)。"""
    errors = []
    for name, fn in (("eastmoney", _indices_eastmoney),
                     ("tencent", _indices_tencent)):
        try:
            rows = fn()
        except SourceError as e:
            errors.append(str(e))
            continue
        if rows:
            return rows, name
        errors.append(f"[{name}] 指数为空")
    raise SourceError("all", "；".join(errors))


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
    """板块（东财 → 新浪 → DuckDB 快照兜底），**带来源与自动择优**。"""
    from . import resilience
    errs = []
    ck = f"sectors:{kind}:{limit}"
    try:
        t0 = time.perf_counter()
        rows = _sectors_eastmoney(kind, limit)
        if rows:
            resilience.record_success("eastmoney", (time.perf_counter() - t0) * 1000.0)
            out = {"rows": rows, "source": "eastmoney", "note": None}
            resilience.cache_save(ck, out, "eastmoney")
            return out
        errs.append("[eastmoney] 板块空行集")
    except SourceError as e:
        resilience.record_failure("eastmoney", str(e))
        errs.append(str(e))
    try:
        t0 = time.perf_counter()
        rows = _sectors_sina(kind)
        resilience.record_success("sina", (time.perf_counter() - t0) * 1000.0)
        rows.sort(key=lambda r: (r.get("change_pct") is None, -(r.get("change_pct") or 0)))
        out = {"rows": rows[:limit], "source": "sina",
               "note": "东财板块端点繁忙，已自动切换新浪备灾源；该源不提供主力净流入与涨跌家数"}
        resilience.cache_save(ck, out, "sina")
        return out
    except SourceError as e:
        resilience.record_failure("sina", str(e))
        errs.append(str(e))
    cached = resilience.cache_load(ck)
    if cached and isinstance(cached[0], dict) and cached[0].get("rows"):
        return {**cached[0], "note": f"实时板块源繁忙，已自动回放最近一次有效快照（{str(cached[2] or '')[:16]}）"}
    raise SourceError("all", "；".join(errs))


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
        code = str(x.get("f12") or "")
        mk = market_of_fund_code(code)
        out.append({"code": code, "name": _clean_name(x.get("f14")),
                    # 行集自带 market/kind：前端点一行直接跳基金页，
                    # 不必自己按前缀猜（猜错就会把 510300 当成场外去查净值）。
                    "market": mk, "kind": classify_kind(code, mk or MARKET_OTC),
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
        code = str(x.get("code") or "")
        mk = market_of_fund_code(code)
        out.append({"code": code, "name": _clean_name(x.get("name")),
                    "market": mk, "kind": classify_kind(code, mk or MARKET_OTC),
                    "price": price, "change_pct": _num(x.get("changepercent")),
                    "change": _num(x.get("pricechange")), "volume": _num(x.get("volume")),
                    "amount": _num(x.get("amount")), "high": _num(x.get("high")),
                    "low": _num(x.get("low"))})
    out.sort(key=lambda r: (r.get("change_pct") is None, -(r.get("change_pct") or 0)))
    return out[:limit]


def funds_block(limit: int = 50, sort_field: str = "f3") -> dict:
    """场内 ETF/LOF（东财 → 新浪 → DuckDB 快照兜底），**带来源**。"""
    from . import resilience
    errs = []
    ck = f"funds_block:{limit}:{sort_field}"
    try:
        t0 = time.perf_counter()
        rows = _funds_eastmoney(limit, sort_field)
        if rows:
            resilience.record_success("eastmoney", (time.perf_counter() - t0) * 1000.0)
            out = {"rows": rows, "source": "eastmoney", "note": None}
            resilience.cache_save(ck, out, "eastmoney")
            return out
        errs.append("[eastmoney] 基金空行集")
    except SourceError as e:
        resilience.record_failure("eastmoney", str(e))
        errs.append(str(e))
    try:
        t0 = time.perf_counter()
        srows = _funds_sina(limit)
        resilience.record_success("sina", (time.perf_counter() - t0) * 1000.0)
        out = {"rows": srows, "source": "sina",
               "note": "东财基金端点繁忙，已自动切换新浪备灾源；该源不提供量比/换手率"}
        resilience.cache_save(ck, out, "sina")
        return out
    except SourceError as e:
        resilience.record_failure("sina", str(e))
        errs.append(str(e))
    cached = resilience.cache_load(ck)
    if cached and isinstance(cached[0], dict) and cached[0].get("rows"):
        return {**cached[0], "note": f"实时基金源繁忙，已自动回放最近一次有效快照（{str(cached[2] or '')[:16]}）"}
    raise SourceError("all", "；".join(errs))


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


def fetch_quotes_sina(pairs: list[tuple[str, str]]) -> dict:
    """新浪批量报价：一次请求拿整张自选列表。

    为什么不是"逐个退回 fetch_quote_sina"：自选池 30 只就要打 30 次，
    每次 0.3~0.8s，页面会转圈十几秒。新浪的 `list=` 原生支持逗号分隔多只。

    返回结构与 `fetch_quotes` 一致（缺的字段填 None，不补 0）。
    """
    if not pairs:
        return {"rows": [], "missing": []}
    syms = [f"{m}{c}" for c, m in pairs]
    # 逗号必须留在 URL 里：requests 会把 params 里的分隔符转成 %2C，
    # 而新浪只认未转义的 `list=a,b`（实测 %2C 会让它当成一个不存在的代码，
    # 返回 `var hq_str_sh600519%2Csz000001="";` —— 看着是 200，其实是空）。
    r = _http_get(
        "https://hq.sinajs.cn/list=" + ",".join(syms),
        None,
        timeout=10,
        headers={"Referer": "https://finance.sina.com.cn/"},
    )
    if r.status_code != 200:
        raise SourceError("sina", f"HTTP {r.status_code}")
    text = r.content.decode("gbk", errors="replace")
    rows = []
    got: set[str] = set()
    for line in text.splitlines():
        m = re.match(r'var hq_str_([a-z]{2})(\d{6})="([^"]*)"', line.strip())
        if not m:
            continue
        market, code, payload = m.group(1), m.group(2), m.group(3)
        if not payload:
            continue
        p = payload.split(",")
        if len(p) < 10:
            continue

        def g(i):
            return _num(p[i]) if len(p) > i else None

        price, prev = g(3), g(2)
        change = None if price is None or prev is None else round(price - prev, 3)
        pct = None if change is None or not prev else round(change / prev * 100, 2)
        rows.append({
            "code": code, "name": _clean_name(p[0]),
            "price": price, "change_pct": pct, "change": change,
            "volume": g(8), "amount": g(9),
            "turnover": None, "pe": None, "high": g(4), "low": g(5),
            "open": g(1), "prev_close": prev,
            "market_cap": None, "float_cap": None, "pb": None,
            "volume_ratio": None, "main_inflow": None,
            "market": market,
        })
        got.add(code)
    missing = [c for c, _ in pairs if c not in got]
    return {"rows": rows, "missing": missing}


def fetch_quotes(codes: list[str]) -> dict:
    """批量报价。codes 为 6 位代码（自动推断市场）。

    返回 {"rows": [...], "missing": [未返回的代码]}。
    missing 必须回传：源少给一只不能被静默吞掉，否则用户会以为该股无行情。
    """
    secids: list[str] = []
    requested: list[str] = []
    pairs: list[tuple[str, str]] = []
    for raw in codes:
        try:
            code, market = parse_symbol(raw)
        except ValueError:
            continue
        secids.append(to_secid(code, market))
        requested.append(code)
        pairs.append((code, market))
    if not secids:
        return {"rows": [], "missing": list(codes)}

    try:
        data = _get_json(
            "https://push2.eastmoney.com/api/qt/ulist.np/get",
            {"fltt": 2, "invt": 2, "fields": _QUOTE_FIELDS, "secids": ",".join(secids)},
            "eastmoney",
        )
    except SourceError as e1:
        # 列表批量端点整段被拒时（2026-12-06 实测 RemoteDisconnected），
        # 不能让整张自选表只剩一列横杠：换新浪批量取一次，缺的字段如实留空。
        try:
            out = fetch_quotes_sina(pairs)
        except SourceError as e2:
            raise SourceError("all", f"{e1}；{e2}") from None
        out["rows"] = [dict(r, source="sina") for r in out["rows"]]
        out["source"] = "sina"
        out["note"] = (f"东财批量报价不可用（{e1}），已切新浪；"
                       "量比/换手/市盈率/市净率/主力净流入该源不提供")
        return out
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
