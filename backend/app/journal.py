"""交易账本：把「我做过什么」算成能核对的持仓、已实现盈亏与业绩曲线。

**为什么必须有这一层。** 组合页（`portfolio.py`）只记录"我现在持有什么"，
它算出来的净值曲线是**按当前权重回溯** —— 等于假设你现在这套仓位三个月前
就是这样。真实操作是分批建仓、中途加减仓、卖飞的票不再回来。三条具体后果：

  1. 用户自己的真实收益曲线，和组合页上那条线本来就不是一条线；
  2. 已实现盈亏完全无处记录 —— 卖掉的那只赚了多少，平台不知道；
  3. 回测只回答"这套规则历史上行不行"，照着做了之后实际行不行，没有落点。

**口径（三条，全部写死在下面）。**

  - **持仓成本用移动加权平均**，不是 FIFO。券商账户对账单就是这么算的，
    FIFO 会让"同一只票卖两次"给出两种成本，用户对不上账。卖出时收入减去
    按平均成本结转的部分，差额即已实现盈亏，并扣掉卖出费用。
  - **业绩曲线用时间加权收益率（TWR）**，不是"总盈亏 / 累计投入"。
    后者会被加仓规模稀释：投 1 万赚 10% 之后追加 10 万，总收益率立刻掉到 1%，
    看起来像"我怎么越做越差"。TWR 把每一笔入金/出金当天剔除，只留净值变化。
    每笔买入视为入金、卖出视为出金 —— 这符合散户实际操作（卖了就是落袋），
    且"卖 A 买 B"会被记为一次出金 + 一次入金，对 TWR 无影响。
  - **取不到价格不补 0**：当日无价（停牌且此前无收盘）就跳过该日并在
    `gaps` 里记一笔，绝不把市值算成 0 —— 那会让曲线出现一个假暴跌。

**book 分 real / paper 两本账**，各算各的：混合统计会让"模拟盘年化 40%"
污染实盘胜率，这种数字比没有数字更糟。
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from . import analytics as ana
from . import indicators as ind
from . import portfolio
from . import sources
from .db import connect

BOOKS = ("real", "paper")
#: buy/sell 是成交；dividend（现金分红）/ split（送转股）是**持仓事件**，
#: 没有成交价也没有对手方，但会改变现金收入或份额。混进来才能把长期
#: 持有的真实收益算对：只记买卖的账本，会把分红收益整块丢掉。
SIDES = ("buy", "sell", "dividend", "split")
_EPS = 1e-6
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_ROWS = 2000

#: 曲线最长取多少个自然日。一年半足够看"这套做法到底行不行"。
DEFAULT_DAYS = 420


class JournalError(ValueError):
    """记账校验失败（参数错、超卖）。与源故障区分开，前者是用户输入问题。"""


# ---------------------------------------------------------------- 校验与写入

def _norm_date(s: Any) -> str:
    txt = str(s or "").strip()
    if not txt:
        raise JournalError("成交日期不能为空")
    if not _DATE_RE.fullmatch(txt):
        raise JournalError(f"成交日期格式应为 YYYY-MM-DD，收到 {txt!r}")
    try:
        d = date.fromisoformat(txt)
    except ValueError:
        raise JournalError(f"成交日期不是一个真实日期：{txt}") from None
    if d > date.today():
        raise JournalError(f"成交日期 {txt} 在未来：请填已经发生的成交")
    return txt


def _norm_num(v: Any, label: str, *, positive: bool) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise JournalError(f"{label}必须是数字") from None
    if x != x or x in (float("inf"), float("-inf")):
        raise JournalError(f"{label}不是有效数字")
    if positive and x <= 0:
        raise JournalError(f"{label}必须大于 0")
    if not positive and x < 0:
        raise JournalError(f"{label}不能为负数")
    return x


def normalize_trade(payload: dict) -> dict:
    """把一条前端提交的成交记录规范成入库形状（不做超卖校验）。

    `dividend` / `split` 的字段含义与买卖不同，必须分开校验：
      - 分红：`price` = **每股派息（税前）**，`shares` = 参与分红的份额，
        `fee` = 红利税（没有就填 0）。现金收入 = price × shares − fee。
      - 送转：`shares` = **新增份额**（10 送 5 就填 5 的整倍数对应的股数），
        `price` 无意义、强制存 0。份额增加而成本总额不变，每股成本自然摊薄。
    """
    book = str(payload.get("book") or "real").strip().lower()
    if book not in BOOKS:
        raise JournalError(f"账本只能是 {'/'.join(BOOKS)}，收到 {book!r}")
    side = str(payload.get("side") or "").strip().lower()
    if side not in SIDES:
        raise JournalError(f"方向只能是 {'/'.join(SIDES)}，收到 {side!r}")
    try:
        inst = sources.parse_instrument(str(payload.get("code") or ""))
    except ValueError as e:
        raise JournalError(str(e)) from None
    kind = str(payload.get("kind") or "").strip() or \
        sources.classify_kind(inst.code, inst.market)
    strategy = str(payload.get("strategy") or "").strip() or None
    note = str(payload.get("note") or "").strip() or None
    name = str(payload.get("name") or "").strip() or None
    if side == "split":
        price, shares_label = 0.0, "新增份额"
    else:
        price = _norm_num(payload.get("price"),
                          "每股派息" if side == "dividend" else "成交价",
                          positive=True)
        shares_label = "参与分红份额" if side == "dividend" else "数量"
    return {
        "book": book,
        "trade_date": _norm_date(payload.get("trade_date")),
        "code": inst.code, "market": inst.market, "kind": kind, "name": name,
        "side": side,
        "price": price,
        "shares": _norm_num(payload.get("shares"), shares_label, positive=True),
        "fee": _norm_num(payload.get("fee") or 0, "费用", positive=False),
        "strategy": strategy, "note": note,
    }


def _fetch_rows(book: str) -> list[dict]:
    conn = connect()
    try:
        recs = conn.execute(
            "SELECT id, book, trade_date, code, market, kind, name, side, "
            "price, shares, fee, strategy, note, created_at "
            "FROM trade_log WHERE book=? ORDER BY trade_date, id", [book]
        ).fetchall()
    finally:
        conn.close()
    cols = ("id", "book", "trade_date", "code", "market", "kind", "name", "side",
            "price", "shares", "fee", "strategy", "note", "created_at")
    return [dict(zip(cols, r)) for r in recs]


def list_trades(book: str = "real", limit: int = MAX_ROWS) -> list[dict]:
    """按成交日正序列出。倒序展示交给前端 —— 入库顺序才是核算顺序。"""
    return _fetch_rows(book)[-limit:]


def delete_trade(trade_id: int, book: str = "real") -> int:
    conn = connect()
    try:
        n = conn.execute("DELETE FROM trade_log WHERE id=? AND book=?",
                         [int(trade_id), book]).rowcount
    finally:
        conn.close()
    return int(n or 0)


def add_trade(payload: dict) -> dict:
    """新增一条成交。超卖直接拒绝并说明差多少 —— 不算"部分成交"糊过去。"""
    t = normalize_trade(payload)
    existing = _fetch_rows(t["book"])
    trial = existing + [{**t, "id": 1 << 62, "created_at": _now()}]
    problems = _replay(trial)[2]
    mine = [p for p in problems if p.get("id") == (1 << 62)]
    if mine:
        raise JournalError(mine[0]["reason"])
    if not t["name"]:
        try:
            t["name"] = _first_name(t["code"], t["market"], t["kind"])
        except Exception:       # 名称取不到不阻断入库，代码本身已校验
            t["name"] = None
    conn = connect()
    try:
        row = conn.execute(
            "INSERT INTO trade_log (book, trade_date, code, market, kind, name, "
            "side, price, shares, fee, strategy, note, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
            [t["book"], t["trade_date"], t["code"], t["market"], t["kind"],
             t["name"], t["side"], t["price"], t["shares"], t["fee"],
             t["strategy"], t["note"], _now()],
        ).fetchone()
    finally:
        conn.close()
    return {**t, "id": int(row[0])}


def _first_name(code: str, market: str, kind: str) -> str | None:
    return portfolio.first_name(code, market, kind)

def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 对账单导入

#: 表头别名。券商导出的列名五花八门（"成交日期"/"发生日期"/"日期"），
#: 只认一种写法等于逼用户先去改文件，所以这里把常见写法都收进来。
_HEADER_ALIASES = {
    "trade_date": ("日期", "成交日期", "发生日期", "交易日期", "date", "trade_date"),
    "code": ("代码", "证券代码", "基金代码", "股票代码", "code", "symbol"),
    "side": ("方向", "买卖标志", "买卖方向", "业务名称", "摘要", "side"),
    "price": ("价格", "成交价", "成交价格", "成交净值", "净值", "price"),
    "shares": ("数量", "成交数量", "成交股数", "份额", "股数", "shares", "qty"),
    "fee": ("费用", "佣金", "手续费", "税费", "fee"),
    "strategy": ("策略", "策略标签", "strategy"),
    "note": ("备注", "note", "memo"),
}

_SIDE_WORDS = {
    "buy": ("买入", "证券买入", "基金申购", "申购", "买", "b"),
    "sell": ("卖出", "证券卖出", "基金赎回", "赎回", "卖", "s"),
    "dividend": ("分红", "红利", "股息", "红利入账", "股息入账", "现金分红"),
    "split": ("送转", "送股", "转增", "红股", "送转股", "拆股"),
}

#: 单次导入上限。逐行入库是 O(n²)（每行都要重放全账本校验超卖），
#: 2000 行会让一次导入卡到十几秒，不如让用户分批，换来每行的确定性。
IMPORT_MAX_ROWS = 500


def _map_header(cells: list[str]) -> dict[str, int] | None:
    """表头 -> 列号。认不出来就返回 None（按固定模板顺序解析）。"""
    norm = [c.strip().lower().lstrip("\ufeff") for c in cells]
    out: dict[str, int] = {}
    for field, names in _HEADER_ALIASES.items():
        for i, c in enumerate(norm):
            if c in names:
                out[field] = i
                break
    # 日期 + 代码 + 数量是硬性三件套，缺一个就不算表头
    return out if {"trade_date", "code", "shares"} <= out.keys() else None


def _map_side(raw: str) -> str:
    """把对账单里的方向词映射成内部 side。

    同时命中两类（如摘要写"申购赎回"）时**报错而不是猜**：猜错方向会把
    一笔卖出当买入入账，份额翻倍、成本翻倍，而账面上看不出任何异常。
    """
    txt = (raw or "").strip().lower()
    hits = [side for side, words in _SIDE_WORDS.items()
            if any(w in txt for w in words)]
    if len(hits) > 1:
        raise JournalError(f"方向「{raw}」同时像 {'/'.join(hits)}，请拆成明确的一行")
    if not hits:
        raise JournalError(f"认不出方向「{raw}」（可填 买入/卖出/分红/送转）")
    return hits[0]


def _parse_statement(text: str) -> tuple[list[dict], list[dict]]:
    """把 CSV 文本解析成待入库的记录。返回 (行, 错误)。

    **错误行不会中断整张对账单**：券商导出的表里常混着"利息归本""基金转换"
    这类与持仓无关的行，因为它们整份导入失败，用户只能手工一顿删。
    """
    import csv
    import io

    body = text.lstrip("\ufeff")
    sample = body[:4096]
    delim = ","
    for cand in (",", "\t", ";"):
        if sample.count(cand) > sample.count(delim):
            delim = cand
    reader = csv.reader(io.StringIO(body), delimiter=delim)
    rows: list[dict] = []
    bad: list[dict] = []
    cols: dict[str, int] | None = None
    for lineno, cells in enumerate(reader, 1):
        if not any(c.strip() for c in cells):
            continue
        if cols is None:
            cols = _map_header(cells)
            if cols is not None:
                continue
            # 没有表头：按模板顺序 日期,代码,方向,价格,数量,费用,策略,备注
            cols = {"trade_date": 0, "code": 1, "side": 2, "price": 3,
                    "shares": 4, "fee": 5, "strategy": 6, "note": 7}
        def cell(field: str) -> str:
            i = cols.get(field)
            return cells[i].strip() if i is not None and i < len(cells) else ""
        try:
            side = _map_side(cell("side"))
            payload = {
                "trade_date": cell("trade_date").replace("/", "-"),
                "code": cell("code"),
                "side": side,
                "price": cell("price") or ("0" if side == "split" else ""),
                "shares": cell("shares"),
                "fee": cell("fee") or 0,
                "strategy": cell("strategy") or None,
                "note": cell("note") or None,
            }
            rows.append(normalize_trade(payload))
        except JournalError as e:
            bad.append({"line": lineno, "reason": str(e), "raw": delim.join(cells)})
    if not rows and not bad:
        raise JournalError("没有解析出任何记录：请确认这是一份带表头的 CSV")
    return rows, bad


def import_statement(text: str, book: str = "real",
                     limit: int = IMPORT_MAX_ROWS) -> dict:
    """按对账单导入多笔记录，逐行校验、逐行入库。

    为什么不能"先全部校验完再一次性写"：超卖校验依赖**前面的行已经入账**。
    分两段做时，第二段里的卖出看不到第一段的买入，于是整张对账单从第一笔
    卖出起全部报"当时没有持仓" —— 明明是正确数据，却集体被拒。
    """
    rows, bad = _parse_statement(text)
    if len(rows) > limit:
        raise JournalError(
            f"单次最多导入 {limit} 行，这次解析出 {len(rows)} 行："
            f"请把对账单按时间拆成几段再导")
    names: dict[tuple[str, str], str | None] = {}
    imported = 0
    for r in rows:
        r["book"] = book
        if not r["name"]:
            key = (r["code"], r["market"])
            if key not in names:
                try:
                    names[key] = _first_name(r["code"], r["market"], r["kind"])
                except Exception:      # 名称取不到不影响入库
                    names[key] = None
            r["name"] = names[key]
        try:
            add_trade(r)
            imported += 1
        except JournalError as e:
            bad.append({"line": None, "reason": str(e),
                        "raw": f"{r['trade_date']} {r['side']} {r['code']} "
                               f"{r['price']:g}×{r['shares']:g}"})
    return {
        "book": book, "imported": imported, "failed": len(bad),
        "rows": imported + len(bad), "errors": bad[:50],
        "note": "逐行入库；失败的行一条都没有写入，原因见 errors",
    }


# ---------------------------------------------------------------- 持仓回放

def _replay(trades: list[dict]) -> tuple[dict, list[dict], list[dict]]:
    """按成交日顺序回放，得到当前持仓、已平仓明细、以及不可执行的记录。

    成本用移动加权平均；`cost_date` 用**金额加权的建仓日**（把日期当序数
    做加权平均），这样"平均持有天数"有明确含义，而不是"最后一次买入到现在"。
    """
    pos: dict[tuple[str, str], dict] = {}
    closed: list[dict] = []
    problems: list[dict] = []
    for t in trades:
        key = (t["code"], t["market"])
        p = pos.get(key)
        if p is None:
            p = pos[key] = {"code": t["code"], "market": t["market"],
                            "kind": t["kind"], "name": t["name"],
                            "shares": 0.0, "cost_total": 0.0,
                            "cost_ord": 0.0, "strategy": None,
                            "dividend": 0.0}
        if t["kind"] and not p["kind"]:
            p["kind"] = t["kind"]
        if t["name"] and not p["name"]:
            p["name"] = t["name"]
        if t["strategy"]:
            p["strategy"] = t["strategy"]
        amt = t["price"] * t["shares"]

        # ---- 现金分红 ----
        # 分红是**收益**，不是"成本回冲"。券商 App 常把它摊进成本（成本价变低），
        # 那只影响"还差多少回本"，会让"我到底赚了多少"看着比实际少。
        # 这里单列累计分红，再并入已实现收益，两个口径都能对上。
        if t["side"] == "dividend":
            if p["shares"] <= _EPS:
                problems.append({
                    "id": t["id"], "trade_date": t["trade_date"],
                    "code": t["code"], "market": t["market"],
                    "reason": f"{t['trade_date']} 记了一笔 {t['code']} 的分红，"
                              f"但当时没有持仓（除权日前已清仓？）",
                })
                continue
            if t["shares"] - p["shares"] > _EPS:
                problems.append({
                    "id": t["id"], "trade_date": t["trade_date"],
                    "code": t["code"], "market": t["market"],
                    "reason": (f"{t['trade_date']} 分红按 {t['shares']:g} 份计算，"
                               f"但当时只持有 {p['shares']:g} 份"),
                })
                continue
            p["dividend"] += amt - t["fee"]
            continue

        # ---- 送转股 ----
        # 份额增加、成本总额不变 ⇒ 每股成本自动摊薄。不产生资金流，
        # 也不改建仓日权重（送的股不是"新买的一笔"）。
        if t["side"] == "split":
            if p["shares"] <= _EPS:
                problems.append({
                    "id": t["id"], "trade_date": t["trade_date"],
                    "code": t["code"], "market": t["market"],
                    "reason": f"{t['trade_date']} 记了 {t['code']} 的送转，但当时没有持仓",
                })
                continue
            p["shares"] += t["shares"]
            continue

        if t["side"] == "buy":
            new_shares = p["shares"] + t["shares"]
            p["cost_total"] += amt + t["fee"]
            p["cost_ord"] += date.fromisoformat(t["trade_date"]).toordinal() * t["shares"]
            p["shares"] = new_shares
            continue

        # ---- 卖出 ----
        if t["shares"] > p["shares"] + _EPS:
            problems.append({
                "id": t["id"], "trade_date": t["trade_date"],
                "code": t["code"], "market": t["market"],
                "reason": (f"{t['trade_date']} 卖出 {t['code']} {t['shares']:g} 份，"
                           f"但当时只持有 {p['shares']:g} 份"
                           f"（差 {t['shares'] - p['shares']:g} 份）"),
            })
            continue
        avg = (p["cost_total"] / p["shares"]) if p["shares"] else 0.0
        cost_out = avg * t["shares"]
        proceeds = amt - t["fee"]
        pnl = proceeds - cost_out
        held_days = None
        if p["shares"] > 0:
            held_days = (date.fromisoformat(t["trade_date"]).toordinal()
                         - p["cost_ord"] / p["shares"])
        closed.append({
            "code": t["code"], "market": t["market"], "kind": p["kind"],
            "name": p["name"] or f"{t['market']}{t['code']}",
            "sell_date": t["trade_date"], "shares": t["shares"],
            "avg_cost": round(avg, 4), "sell_price": t["price"],
            "pnl": round(pnl, 2),
            "pnl_pct": (pnl / cost_out) if cost_out else None,
            "hold_days": (None if held_days is None else round(held_days, 1)),
            "strategy": t["strategy"] or p["strategy"],
        })
        p["cost_total"] -= cost_out
        p["cost_ord"] -= (p["cost_ord"] / p["shares"]) * t["shares"] if p["shares"] else 0
        p["shares"] -= t["shares"]
        if p["shares"] <= _EPS:
            p["shares"] = 0.0
            p["cost_total"] = 0.0
            p["cost_ord"] = 0.0
    return pos, closed, problems


# ---------------------------------------------------------------- 盯市与曲线

def _price_panel(keys: list[tuple[str, str, str]], days: int) -> tuple[dict, dict, list]:
    """取一组标的的收盘/净值序列。返回 (levels, meta, failures)。

    `levels[k]` 是 {日期: 价格}；取不到的标的进 `failures`，**不当作 0**。
    """
    levels: dict[tuple[str, str], dict[str, float]] = {}
    meta: dict[tuple[str, str], dict] = {}
    failures: list[dict] = []
    for code, market, kind in keys:
        k = (code, market)
        try:
            s = portfolio.series_for(code, market, kind, days)
        except Exception as e:
            failures.append({"key": f"{market}{code}", "reason": str(e)})
            levels[k] = {}
            meta[k] = {"name": f"{market}{code}", "latest": None, "latest_date": None}
            continue
        lv = {d: v for d, v in (s.get("level") or {}).items() if v is not None}
        levels[k] = lv
        meta[k] = {"name": s.get("name"), "latest": s.get("latest"),
                   "latest_date": s.get("latest_date"),
                   "source": s.get("source"), "kind": s.get("kind") or kind}
        if not lv and s.get("latest") is None:
            failures.append({"key": f"{market}{code}",
                             "reason": "源未返回任何价格序列"})
    return levels, meta, failures


def ledger(book: str = "real", days: int = DEFAULT_DAYS) -> dict:
    """一本账的全貌：持仓、已实现、业绩曲线、基准、策略归因。"""
    trades = _fetch_rows(book)
    pos, closed, problems = _replay(trades)
    as_of = _now()
    if not trades:
        return {
            "book": book, "trades": [], "positions": [], "closed": [],
            "problems": [], "summary": _empty_summary(),
            "curve": [], "benchmark": {}, "metrics": {}, "by_strategy": [],
            "failures": [], "gaps": [], "as_of": as_of,
            "note": "账本为空：没有成交记录就算不出持仓与业绩",
        }

    # 只要还有份额的标的（含当日刚清仓的，用于最后一天盯市）
    keys = [(p["code"], p["market"], p["kind"]) for p in pos.values()]
    levels, meta, failures = _price_panel(keys, days)

    # ---- 当前持仓 ----
    positions: list[dict] = []
    for (code, market), p in pos.items():
        if p["shares"] <= _EPS:
            continue
        m = meta.get((code, market)) or {}
        price = m.get("latest")
        if price is None:
            lv = levels.get((code, market)) or {}
            price = lv[max(lv)] if lv else None
        avg = p["cost_total"] / p["shares"] if p["shares"] else None
        mv = price * p["shares"] if price is not None else None
        positions.append({
            "key": f"{market}{code}", "code": code, "market": market,
            "kind": p["kind"], "name": p["name"] or m.get("name") or f"{market}{code}",
            "shares": round(p["shares"], 4),
            "avg_cost": round(avg, 4) if avg is not None else None,
            "cost_total": round(p["cost_total"], 2),
            "price": price, "price_date": m.get("latest_date"),
            "market_value": round(mv, 2) if mv is not None else None,
            "pnl": (round(mv - p["cost_total"], 2) if mv is not None else None),
            "pnl_pct": ((mv / p["cost_total"] - 1) if mv is not None and p["cost_total"]
                        else None),
            "strategy": p["strategy"],
            "dividend": round(p["dividend"], 2),
            "priced": price is not None,
        })
    positions.sort(key=lambda x: -(x["market_value"] or 0))

    priced = [p for p in positions if p["priced"]]
    mv_now = sum(p["market_value"] for p in priced)
    cost_now = sum(p["cost_total"] for p in priced)
    realized_trade = sum(c["pnl"] for c in closed)
    # 分红现金也是**落袋的收益**：只统计卖出盈亏，长持高股息标的会被系统性低估。
    dividend_income = sum(p["dividend"] for p in pos.values())
    realized = realized_trade + dividend_income
    gross_buys = sum(t["price"] * t["shares"] + t["fee"]
                     for t in trades if t["side"] == "buy")
    invested = gross_buys - sum(t["price"] * t["shares"] - t["fee"]
                                for t in trades if t["side"] == "sell")
    # 有仓取不到价时浮动盈亏**不可知**：只拿有价的那几只求和会少算一块，
    # 看起来像"其实亏得不多"。这时宁可不给总盈亏，也不给半个数。
    complete = len(priced) == len(positions)
    unreal = (mv_now - cost_now) if complete else None
    total = (realized + unreal) if unreal is not None else None

    curve, gaps = _nav_curve(trades, pos, levels, days)
    bench = portfolio.benchmark(curve) if len(curve) > 1 else {}
    metrics = {}
    if len(curve) > 2:
        vals = [c["value"] for c in curve]
        rets = ana.returns_from_levels(vals)
        metrics = {
            "annual_return": ind.annualized_return(vals, len(vals)),
            "max_drawdown": ind.max_drawdown(vals),
            "volatility": ind.volatility(rets),
            "sharpe": ind.sharpe(rets, 0.02),
            "win_rate": ana.win_rate(rets),
            "samples": len(vals),
            "basis": "按成交流水逐日盯市的时间加权收益率",
        }

    return {
        "book": book,
        "trades": trades,
        "positions": positions,
        "closed": closed[::-1][:200],
        "problems": problems,
        "summary": {
            "trades": len(trades),
            "buys": sum(1 for t in trades if t["side"] == "buy"),
            "sells": sum(1 for t in trades if t["side"] == "sell"),
            "dividends": sum(1 for t in trades if t["side"] == "dividend"),
            "splits": sum(1 for t in trades if t["side"] == "split"),
            "open_count": len(positions),
            "closed_count": len(closed),
            "market_value": round(mv_now, 2) if priced else None,
            "open_cost": round(cost_now, 2) if priced else None,
            "unrealized": round(unreal, 2) if unreal is not None else None,
            "realized": round(realized, 2),
            "realized_trade": round(realized_trade, 2),
            "dividend_income": round(dividend_income, 2),
            "invested": round(invested, 2),
            "gross_buys": round(gross_buys, 2),
            "total_pnl": round(total, 2) if total is not None else None,
            # 分母用**累计买入总额**，不用净投入：把卖出的钱减掉后，
            # 清仓时净投入趋近 0，收益率会飙到几百个百分点，纯属自欺。
            "total_pnl_pct": (total / gross_buys)
                             if total is not None and gross_buys else None,
            "win_count": sum(1 for c in closed if c["pnl"] > 0),
            "lose_count": sum(1 for c in closed if c["pnl"] <= 0),
            "win_rate": (sum(1 for c in closed if c["pnl"] > 0) / len(closed))
                        if closed else None,
            "avg_hold_days": (sum(c["hold_days"] for c in closed
                                  if c["hold_days"] is not None)
                              / max(1, sum(1 for c in closed
                                           if c["hold_days"] is not None)))
                             if closed else None,
            "profit_factor": _profit_factor(closed),
        },
        "curve": curve,
        "benchmark": bench,
        "metrics": metrics,
        "by_strategy": _by_strategy(closed, positions),
        "failures": failures,
        "gaps": gaps[:20],
        "as_of": as_of,
        "note": ("已实现盈亏按移动加权平均成本结转，卖出费用已扣，"
                 "现金分红计入已实现收益；业绩曲线为时间加权收益率，"
                 "已剔除入金/出金影响，分红按收益计入"),
    }


def _empty_summary() -> dict:
    return {k: None for k in (
        "market_value", "open_cost", "unrealized", "total_pnl", "total_pnl_pct",
        "win_rate", "avg_hold_days", "profit_factor")} | {
        "trades": 0, "buys": 0, "sells": 0, "dividends": 0, "splits": 0,
        "open_count": 0, "closed_count": 0,
        "realized": 0.0, "realized_trade": 0.0, "dividend_income": 0.0,
        "invested": 0.0, "gross_buys": 0.0,
        "win_count": 0, "lose_count": 0,
    }


def _profit_factor(closed: list[dict]) -> float | None:
    """盈亏比：总盈利 / 总亏损。没有亏损笔时返回 None（∞ 不能当数字上屏）。"""
    win = sum(c["pnl"] for c in closed if c["pnl"] > 0)
    lose = -sum(c["pnl"] for c in closed if c["pnl"] < 0)
    if lose <= 0:
        return None
    return round(win / lose, 3)


def _by_strategy(closed: list[dict], positions: list[dict]) -> list[dict]:
    """策略归因：同一标签下的平仓成绩 + 还在手上的仓位。

    没有标签的成交归到「未标注」，如实显示 —— 不为了让表好看而丢掉它们。
    """
    buckets: dict[str, dict] = {}
    for c in closed:
        tag = c.get("strategy") or "未标注"
        b = buckets.setdefault(tag, {"strategy": tag, "closed": 0, "wins": 0,
                                     "realized": 0.0, "hold_days": 0.0, "held": 0,
                                     "open_count": 0, "open_value": 0.0})
        b["closed"] += 1
        b["realized"] += c["pnl"]
        if c["pnl"] > 0:
            b["wins"] += 1
        if c["hold_days"] is not None:
            b["hold_days"] += c["hold_days"]
            b["held"] += 1
    for p in positions:
        tag = p.get("strategy") or "未标注"
        b = buckets.setdefault(tag, {"strategy": tag, "closed": 0, "wins": 0,
                                     "realized": 0.0, "hold_days": 0.0, "held": 0,
                                     "open_count": 0, "open_value": 0.0})
        b["open_count"] += 1
        b["open_value"] += p.get("market_value") or 0
    out = []
    for b in buckets.values():
        out.append({
            "strategy": b["strategy"],
            "closed": b["closed"], "open_count": b["open_count"],
            "win_rate": (b["wins"] / b["closed"]) if b["closed"] else None,
            "realized": round(b["realized"], 2),
            "avg_hold_days": round(b["hold_days"] / b["held"], 1) if b["held"] else None,
            "open_value": round(b["open_value"], 2),
        })
    out.sort(key=lambda x: (-x["realized"], -x["open_value"]))
    return out


def _nav_curve(trades: list[dict], pos: dict, levels: dict,
               days: int) -> tuple[list[dict], list[dict]]:
    """逐日盯市，算时间加权收益率曲线。

    每一步都按"当日收盘后的持仓"算市值，资金流当天从收益里剔除：
        r_t = (MV_t - MV_{t-1} - CF_t) / MV_{t-1}
    首日建仓 MV_{t-1} = 0，收益记 0（当天没有可比的起点）。
    """
    start = date.fromisoformat(trades[0]["trade_date"])
    # 交易日轴：所有涉及标的价格日期的并集，且不早于首笔成交
    axis: set[str] = set()
    for lv in levels.values():
        axis |= {d for d in lv if d >= start.isoformat()}
    for t in trades:
        axis.add(t["trade_date"])
    dates = sorted(axis)
    if not dates:
        return [], [{"date": start.isoformat(), "reason": "没有任何可用的价格日期"}]

    # 成交按日聚合：份额变动与资金流
    by_date: dict[str, list[dict]] = {}
    for t in trades:
        by_date.setdefault(t["trade_date"], []).append(t)

    held: dict[tuple[str, str], float] = {}
    last_price: dict[tuple[str, str], float] = {}
    nav = 1.0
    prev_mv = 0.0
    out: list[dict] = []
    gaps: list[dict] = []
    cursor = 0
    pending = sorted(by_date)
    for d in dates:
        while cursor < len(pending) and pending[cursor] <= d:
            for t in by_date[pending[cursor]]:
                k = (t["code"], t["market"])
                if t["side"] == "split":
                    # 送转只改份额。价格**不能**拿这笔记录当锚点：
                    # 那里面存的是"新增份额"，不是价格。
                    held[k] = held.get(k, 0.0) + t["shares"]
                    continue
                if t["side"] == "dividend":
                    continue        # 份额不变；分红只影响当天的资金流
                sign = 1 if t["side"] == "buy" else -1
                held[k] = held.get(k, 0.0) + sign * t["shares"]
                if held[k] <= _EPS:
                    held[k] = 0.0
                # 成交价本身就是可靠的价格锚点：当天源里没有这根K线
                # （停牌、节假日补记）时，若没有它，买入带来的资金流会
                # 找不到对应的市值 —— 曲线会凭空出现一次"买入即暴跌"。
                last_price[k] = t["price"]
            cursor += 1
        cf = 0.0
        for t in by_date.get(d, []):
            amt = t["price"] * t["shares"]
            if t["side"] == "buy":
                cf += amt + t["fee"]
            elif t["side"] == "sell":
                cf -= (amt - t["fee"])
            elif t["side"] == "dividend":
                # 分红现金离开这只持仓（不自动再投），所以是**负**资金流：
                # r = (MV_t − MV_{t−1} − CF) / MV_{t−1} 里 CF 为负，
                # 等于把分红额加回收益 —— 这正是"分红是收益"的正确算法。
                cf -= (amt - t["fee"])

        mv = 0.0
        missing = []
        for k, sh in held.items():
            if sh <= _EPS:
                continue
            lv = levels.get(k) or {}
            px = lv.get(d)
            if px is None:
                px = last_price.get(k)
                if px is None:
                    missing.append(f"{k[1]}{k[0]}")
                    continue
            else:
                last_price[k] = px
            mv += px * sh
        if missing:
            gaps.append({"date": d, "missing": missing,
                         "reason": "当日无价且此前无收盘，该日市值不完整"})
        if prev_mv > _EPS:
            r = (mv - prev_mv - cf) / prev_mv
            # 单日 ±50% 在 A 股不可能出现，出现就是价格口径错了 —— 宁可截断报警
            if abs(r) > 0.5:
                gaps.append({"date": d, "missing": [],
                             "reason": f"单日收益 {r:.1%} 超出 A 股可能范围，已按 0 处理"})
                r = 0.0
            nav *= (1 + r)
        out.append({"date": d, "value": round(nav, 6), "market_value": round(mv, 2),
                    "cash_flow": round(cf, 2)})
        prev_mv = mv
    return out, gaps
