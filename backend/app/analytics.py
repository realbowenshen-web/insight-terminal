"""业绩与风险分析 —— **基金详情与组合评估共用同一套实现**。

为什么单独成模块：这两块最容易各写一套指标，于是"基金的近一年收益"
和"组合的近一年收益"用不同的年化方式、不同的无风险利率，两个数字放在
同一屏上互相打架，用户根本不知道该信哪个。同源是硬要求，不是代码洁癖。

口径写死在这里（而不是散落各处）：
  - 交易周期 252 天/年；
  - 无风险利率默认 2.0%（十年国债的大致中枢），可显式覆盖；
  - 年化用**几何**口径（`(末/初)^(252/n)-1`），不用日均×252 —— 后者在
    波动大时会把收益算高，是基金宣传页常见的美化手法，这里不做；
  - 收益序列一律是**日收益小数**（0.012 = +1.2%），入参若已是净值序列
    请先调 `returns_from_levels()`。
"""
from __future__ import annotations

from typing import Sequence

from . import indicators as ind

Num = float | None

TRADING_DAYS = 252
DEFAULT_RF = 0.02


def returns_from_levels(levels: Sequence[Num]) -> list[Num]:
    """净值/价格序列 → 日收益序列（首日为 None）。

    None 的处理：任一端缺失就输出 None，**不用 0 填充**。
    填 0 会把停牌/缺数据的日子当成"平盘"，直接压低波动率、抬高夏普，
    这是把"数据没取到"伪装成"那天没涨没跌"。
    """
    out: list[Num] = []
    prev: Num = None
    for v in levels:
        if prev is None or v is None or prev == 0:
            out.append(None)
        else:
            out.append(v / prev - 1)
        prev = v if v is not None else prev
    return out


def sortino(returns: Sequence[Num], rf: float = DEFAULT_RF) -> Num:
    """索提诺比率：只惩罚下行波动。

    夏普把上涨波动也算成风险，对"涨得猛"的策略不公平；索提诺只看跌的部分。
    两个都给出，让用户自己选口径 —— 只给夏普会掩盖偏度问题。
    """
    vals = [r for r in returns if r is not None]
    if len(vals) < 20:
        return None
    excess = [v - rf / TRADING_DAYS for v in vals]
    mean = sum(excess) / len(excess)
    downside = [v for v in excess if v < 0]
    if len(downside) < 2:
        return None
    dd = (sum(v * v for v in downside) / len(downside)) ** 0.5
    if dd == 0:
        return None
    return mean / dd * (TRADING_DAYS ** 0.5)


def calmar(levels: Sequence[Num], trading_days: int) -> Num:
    """卡玛比率 = 年化收益 / |最大回撤|。衡量"每承受 1% 回撤换来多少年化"。"""
    mdd = ind.max_drawdown(levels)
    ar = ind.annualized_return(levels, trading_days)
    if mdd is None or ar is None or mdd == 0:
        return None
    return ar / abs(mdd)


def win_rate(returns: Sequence[Num]) -> Num:
    """上涨天数占比。**分母排除 None**，不是排除 0（平盘算"没涨"，进分母）。"""
    vals = [r for r in returns if r is not None]
    if not vals:
        return None
    return sum(1 for r in vals if r > 0) / len(vals)


def period_returns(dates: Sequence[str], levels: Sequence[Num]) -> dict:
    """按自然区间算阶段收益：近 1 周 / 1 月 / 3 月 / 6 月 / 1 年 / 3 年 / 成立以来。

    为什么用**日历区间**而不是"最后 N 根"：基金和股票交易日不同（场外基金
    没有盘中，节假日也不完全一致），用根数对齐会让两个标的的"近一月"覆盖
    不同区间，横向比较就失真了。

    找不到起点（历史不够长）就返回 None，**绝不退化成"有多少算多少"** ——
    那会把一只成立 2 个月的基金的"近 3 年收益"算成 2 个月收益，看起来还很漂亮。
    """
    if not dates or not levels or len(dates) != len(levels):
        return {}
    last_d, last_v = dates[-1], levels[-1]
    if last_v is None:
        return {}

    def _find(target: str) -> Num:
        """找 <= target 的最后一根。"""
        best: Num = None
        for d, v in zip(dates, levels):
            if d <= target and v is not None:
                best = v
        return best

    from datetime import date, timedelta

    try:
        y, m, dd = (int(x) for x in last_d[:10].split("-"))
        end = date(y, m, dd)
    except (ValueError, IndexError):
        return {}

    spans = {
        "1w": timedelta(days=7),
        "1m": timedelta(days=30),
        "3m": timedelta(days=91),
        "6m": timedelta(days=182),
        "1y": timedelta(days=365),
        "3y": timedelta(days=1095),
    }
    out: dict = {}
    for key, delta in spans.items():
        start = (end - delta).isoformat()
        sv = _find(start)
        out[key] = None if sv in (None, 0) else last_v / sv - 1
    first = next((v for v in levels if v is not None), None)
    out["since"] = None if first in (None, 0) else last_v / first - 1
    return out


def monthly_returns(dates: Sequence[str], levels: Sequence[Num]) -> list[dict]:
    """月度收益（按自然月聚合）。用于热力图 —— 一眼看出"哪几个月在亏"。"""
    if not dates or not levels:
        return []
    buckets: dict[str, Num] = {}
    order: list[str] = []
    for d, v in zip(dates, levels):
        if v is None or not d:
            continue
        key = d[:7]
        if key not in buckets:
            buckets[key] = v
            order.append(key)
        else:
            # 记录每月最后一根（月末净值）
            buckets[key] = v
    out = []
    prev: Num = None
    for key in order:
        v = buckets[key]
        # 月收益 = 本月末 / 上月末 - 1（首月无上月，用本月首个净值兜底）
        out.append({"month": key, "level": v,
                    "ret": None if prev in (None, 0) or v is None else v / prev - 1})
        prev = v
    return out


def correlation(a: Sequence[Num], b: Sequence[Num]) -> Num:
    """两条日收益序列的相关系数。长度不等按尾部对齐（短的那个决定长度）。

    为什么尾部对齐：不同标的停牌日不同，按头部对齐会让"最近"错位。
    """
    n = min(len(a), len(b))
    if n < 20:
        return None
    xs, ys = [], []
    for i in range(len(a) - n, len(a)):
        va, vb = a[i], b[len(b) - n + (i - (len(a) - n))]
        if va is None or vb is None:
            continue
        xs.append(va)
        ys.append(vb)
    if len(xs) < 20:
        return None
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    # 🔴 方差"等于 0"不能只判 `vx <= 0`：恒定序列（全 0.01）在浮点下算出来的
    # 均值不精确等于 0.01，残差平方和是个 1e-35 量级的**非零**小数，于是
    # cov/√(vx·vy) 恰好约成 1.0 —— "两条都不动的线"被报成"完全正相关 1.00"。
    #
    # 为什么本地一直是绿的、CI 才红：**Python 3.12 起 `sum()` 对 float 改用
    # 补偿求和**（Neumaier），残差被消掉；3.11 没有，残差留下来。同一份代码
    # 两种结果，是解释器差异，不是数据差异 —— 这种 bug 只能靠"相对量级"判，
    # 不能靠"绝对是否等于 0"判。
    if vx <= 0 or vy <= 0:
        return None
    sx = (vx / len(xs)) ** 0.5
    sy = (vy / len(ys)) ** 0.5
    # 容忍线 = 该序列最大绝对值的 1e-12。为什么是这个量级：
    #   · 3.11 那条路径的残差只有 ~1e-17（均值误差量级），1e-12 能稳稳兜住；
    #   · float64 相对精度 ~1e-16，1e-12 已是它的 1e4 倍，不会误杀真实的微小波动；
    #   · 真实日收益的波动比 1e-12 大好几个数量级（最小也是 1e-4 量级）。
    if sx <= max((abs(v) for v in xs), default=0.0) * 1e-12:
        return None
    if sy <= max((abs(v) for v in ys), default=0.0) * 1e-12:
        return None
    r = cov / (vx ** 0.5 * vy ** 0.5)
    # 归一化后可能因舍入出界（1.0000000000000002），上屏会变成 "1.00" 但排序/比较会出错
    return max(-1.0, min(1.0, r))


def hhi(weights: Sequence[float]) -> Num:
    """赫芬达尔指数（0~1）。权重按小数（0.25=25%）。

    HHI = Σ w²。单一标的满仓 = 1，完全均分 10 只 = 0.1。
    为什么用它而不是"前 N 大占比"：HHI 对"少数几只特别重"更敏感，
    前 N 大占比在 N 取 5 时会漏掉"第 6 名也占 20%"的情况。
    """
    ws = [w for w in weights if w and w > 0]
    if not ws:
        return None
    total = sum(ws)
    if total <= 0:
        return None
    return sum((w / total) ** 2 for w in ws)


def top_n_weight(weights: Sequence[float], n: int = 5) -> Num:
    """前 n 大权重合计（小数口径）。"""
    ws = sorted([w for w in weights if w and w > 0], reverse=True)
    if not ws:
        return None
    total = sum(ws)
    if total <= 0:
        return None
    return sum(ws[:n]) / total


def concentration_grade(h: Num) -> str:
    """HHI 分档。阈值取业界常用经验值（<0.15 分散 / 0.15~0.25 偏集中 / >0.25 高度集中）。

    不设"合格线"判死刑 —— 集中不一定错（看好就该重仓），
    只提示风险等级，把判断权留给用户。
    """
    if h is None:
        return "无法判定"
    if h < 0.15:
        return "分散"
    if h < 0.25:
        return "偏集中"
    return "高度集中"


def attribution(rows: Sequence[dict]) -> list[dict]:
    """收益归因：每个标的贡献了多少**金额**和多少**权重百分点**。

    入参每行需含 weight（小数）与 ret（区间收益小数）。
    贡献额按"权重 × 收益 × 总市值"口径由调用方补总市值，这里只回权重贡献。

    为什么必须做归因：组合涨 3% 时用户最想知道"是谁赚的"。
    只给一个总收益，等于把最 actionable 的信息藏起来。
    """
    out = []
    for r in rows:
        w = r.get("weight")
        ret = r.get("ret")
        out.append({**r,
                    "contrib": None if w is None or ret is None else w * ret})
    out.sort(key=lambda x: (x["contrib"] is None, -(x["contrib"] or 0)))
    return out
