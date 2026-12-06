"""财报异常信号：从公开财务指标里找「数字之间互相矛盾」的地方。

先把名字说清楚：**这不是「财务造假识别」**。造假是事实认定，需要原始凭证、
关联方流水、审计底稿；公开指标只能给出「异常组合」——同一组数字在正常经营里
也能出现（行业周期、并表、渠道压货）。所以本模块的每个结论都必须带上它依据的
数字与阈值，界面上的措辞是「异常信号」，不是「造假」。

八条判据，都写成纯函数式规则，输入只有 `periods`，不碰网络：
每条都要能回答「哪个数、跟谁比、差多少」，只给一句形容词的规则一律不要。

口径提醒（与 fundamentals 一致）：报告期是**年初至今累计**，比率字段**本身
就是百分数**。同比一律拿「去年同一报告期」比 —— 用上一期（Q2 vs Q3）比是
环比，季节性会直接把它毁掉。
"""
from __future__ import annotations

from typing import Any

from . import fundamentals
from .sources import SourceError

#: 判据的门槛集中在这里，方便一次说清「红/黄」的界线从哪来。
#: 这些值取自 A 股常见的财报排雷经验值，不是拟合出来的最优参数 ——
#: 界面上会把实际数字一起显示，用户自己能判断「差一点」还是「差很多」。
RED_OCF = 0.3      # 经营现金流/净利润
AMBER_OCF = 0.7
RED_CASH_REV = 0.7  # 销售收现/营业收入
AMBER_CASH_REV = 0.85
RED_PROFIT_Q = 0.5  # 扣非/归母
AMBER_PROFIT_Q = 0.7
RED_GROSS_DROP = -6.0   # 毛利率同比变动（百分点）
AMBER_GROSS_DROP = -3.0
AMBER_DAYS_RATIO = 1.3  # 周转天数同比放大倍数
RED_DAYS_RATIO = 2.0
#: 周转天数的**下限门槛**。低于这个绝对值时「同比放大 8 倍」毫无意义：
#: 茅台应收账款周转 0.4 天（现款现货），去年 0.05 天，倍数 8 倍 —— 这不是
#: 放宽信用，是分母太小。不设门槛，这条判据会在蓝筹股上常年误报。
MIN_RECEIVABLE_DAYS = 15.0
MIN_INVENTORY_DAYS = 30.0
AMBER_DEBT = 80.0       # 资产负债率 %
RED_DEBT = 90.0

NOTES = (
    "比率字段为百分数（毛利率 89.58 即 89.58%）",
    "同比对比的是去年同一报告期，不是上一季",
    "异常信号是公开指标的矛盾组合，不能据此认定财务造假",
)


def _flag(key: str, name: str, level: str, text: str,
          value: float | None = None, basis: str | None = None) -> dict:
    return {"key": key, "name": name, "level": level, "text": text,
            "value": value, "basis": basis}


def _na(key: str, name: str, why: str) -> dict:
    return _flag(key, name, "na", why)


def _year_ago(periods: list[dict], latest: dict) -> dict | None:
    """去年同一报告期。找不到就是 None —— 不拿「上一期」凑数。"""
    p = latest.get("period") or ""
    if len(p) < 10:
        return None
    target = f"{int(p[:4]) - 1}{p[4:]}"
    for row in periods:
        if row.get("period") == target:
            return row
    return None


def _div(a: float | None, b: float | None) -> float | None:
    if a is None or b in (None, 0):
        return None
    return a / b


def analyze_periods(periods: list[dict]) -> dict:
    """纯函数：给定财报序列（新→旧），产出信号列表。

    金融业（源方没有毛利率口径）单独处理：银行/保险的经营现金流与「销售收现」
    本来就不是工商企业那个含义，硬套阈值只会得到一条永久红旗。
    """
    if not periods:
        raise SourceError("eastmoney", "没有可判定的财报期")
    latest = periods[0]
    yoy = _year_ago(periods, latest)
    is_financial = latest.get("gross_margin_pct") is None

    flags: list[dict] = []

    # ① 利润含金量：赚到的利润里有多少变成了现金。
    ocf = latest.get("ocf_to_profit")
    if is_financial:
        flags.append(_na("ocf", "利润含金量", "金融业经营现金流口径不同，不参与该判据"))
    elif ocf is None:
        flags.append(_na("ocf", "利润含金量", "该期没有经营现金流口径（降级源不提供）"))
    elif ocf < RED_OCF:
        flags.append(_flag("ocf", "利润含金量", "red",
                           f"经营现金流/净利 {ocf:.2f}，低于 {RED_OCF}——利润基本没变成现金",
                           ocf, latest.get("ocf_to_profit_basis")))
    elif ocf < AMBER_OCF:
        flags.append(_flag("ocf", "利润含金量", "amber",
                           f"经营现金流/净利 {ocf:.2f}，低于 {AMBER_OCF}", ocf,
                           latest.get("ocf_to_profit_basis")))
    else:
        flags.append(_flag("ocf", "利润含金量", "ok",
                           f"经营现金流/净利 {ocf:.2f}", ocf,
                           latest.get("ocf_to_profit_basis")))

    # ② 收入含金量：确认的收入有没有收到钱。
    cash_rev = latest.get("sales_cash_to_revenue")
    if is_financial:
        flags.append(_na("cash_rev", "收入含金量", "金融业无销售收现口径"))
    elif cash_rev is None:
        flags.append(_na("cash_rev", "收入含金量", "该期没有销售收现口径（降级源不提供）"))
    elif cash_rev < RED_CASH_REV:
        flags.append(_flag("cash_rev", "收入含金量", "red",
                           f"销售收现/营收 {cash_rev:.2f}，低于 {RED_CASH_REV}", cash_rev))
    elif cash_rev < AMBER_CASH_REV:
        flags.append(_flag("cash_rev", "收入含金量", "amber",
                           f"销售收现/营收 {cash_rev:.2f}，低于 {AMBER_CASH_REV}", cash_rev))
    else:
        flags.append(_flag("cash_rev", "收入含金量", "ok",
                           f"销售收现/营收 {cash_rev:.2f}", cash_rev))

    # ③ 利润构成：扣非占归母的比例，越低说明越靠非经常性损益撑。
    pq = latest.get("profit_quality")
    if pq is None:
        flags.append(_na("profit_quality", "利润构成", "该期没有扣非口径（降级源不提供）"))
    elif pq < RED_PROFIT_Q:
        flags.append(_flag("profit_quality", "利润构成", "red",
                           f"扣非/归母 {pq:.2f}，低于 {RED_PROFIT_Q}——利润主要来自非经常性损益",
                           pq))
    elif pq < AMBER_PROFIT_Q:
        flags.append(_flag("profit_quality", "利润构成", "amber",
                           f"扣非/归母 {pq:.2f}，低于 {AMBER_PROFIT_Q}", pq))
    else:
        flags.append(_flag("profit_quality", "利润构成", "ok", f"扣非/归母 {pq:.2f}", pq))

    # ④ 毛利率同比：降价换量最直观的痕迹。
    gm, gm0 = latest.get("gross_margin_pct"), (yoy or {}).get("gross_margin_pct")
    if gm is None or gm0 is None:
        flags.append(_na("gross", "毛利率同比", "缺少去年同期的毛利率口径"))
    else:
        delta = round(gm - gm0, 2)
        if delta <= RED_GROSS_DROP:
            flags.append(_flag("gross", "毛利率同比", "red",
                               f"毛利率 {gm:.2f}%，同比 {delta:+.2f} 个百分点", delta))
        elif delta <= AMBER_GROSS_DROP:
            flags.append(_flag("gross", "毛利率同比", "amber",
                               f"毛利率 {gm:.2f}%，同比 {delta:+.2f} 个百分点", delta))
        else:
            flags.append(_flag("gross", "毛利率同比", "ok",
                               f"毛利率 {gm:.2f}%，同比 {delta:+.2f} 个百分点", delta))

    # ⑤⑥ 周转天数：应收（放宽信用换收入）、存货（滞销）。
    # 只在「营收还在增长」时才算红旗：营收下滑时周转天数天然变长，
    # 那不是造假信号，是生意变差 —— 两件事不能用同一条判据。
    rev_yoy = latest.get("revenue_yoy_pct")
    growing = rev_yoy is not None and rev_yoy > 0
    flags.append(_days_flag("receivable", "应收账款周转天数",
                            latest.get("receivable_days"),
                            (yoy or {}).get("receivable_days"), growing,
                            MIN_RECEIVABLE_DAYS))
    flags.append(_days_flag("inventory", "存货周转天数",
                            latest.get("inventory_days"),
                            (yoy or {}).get("inventory_days"), growing,
                            MIN_INVENTORY_DAYS))

    # ⑦ 增收不增利。
    pft_yoy = latest.get("net_profit_yoy_pct")
    if rev_yoy is None or pft_yoy is None:
        flags.append(_na("divergence", "增收不增利", "缺少营收或净利同比"))
    elif rev_yoy > 0 and pft_yoy < -30:
        flags.append(_flag("divergence", "增收不增利", "red",
                           f"营收 {rev_yoy:+.2f}% 而净利 {pft_yoy:+.2f}%", pft_yoy))
    elif rev_yoy > 5 and pft_yoy < -10:
        flags.append(_flag("divergence", "增收不增利", "amber",
                           f"营收 {rev_yoy:+.2f}% 而净利 {pft_yoy:+.2f}%", pft_yoy))
    else:
        flags.append(_flag("divergence", "增收不增利", "ok",
                           f"营收 {rev_yoy:+.2f}% / 净利 {pft_yoy:+.2f}%"))

    # ⑧ 资产负债率。金融业本来就在 90% 以上（存款是负债），不适用。
    debt = latest.get("debt_ratio_pct")
    if is_financial:
        flags.append(_na("debt", "资产负债率", "金融业负债率口径不同，不参与该判据"))
    elif debt is None:
        flags.append(_na("debt", "资产负债率", "该期没有负债率口径（降级源不提供）"))
    elif debt >= RED_DEBT:
        flags.append(_flag("debt", "资产负债率", "red", f"资产负债率 {debt:.2f}%", debt))
    elif debt >= AMBER_DEBT:
        flags.append(_flag("debt", "资产负债率", "amber", f"资产负债率 {debt:.2f}%", debt))
    else:
        flags.append(_flag("debt", "资产负债率", "ok", f"资产负债率 {debt:.2f}%", debt))

    counts = {lv: sum(1 for f in flags if f["level"] == lv)
              for lv in ("red", "amber", "ok", "na")}
    scored = counts["red"] * 2 + counts["amber"]
    if not counts["red"] and not counts["amber"]:
        summary = "八条判据均未触发" if counts["na"] == 0 else \
                  f"未触发异常（{counts['ok']} 条正常，{counts['na']} 条不适用）"
    else:
        names = "、".join(f["name"] for f in flags if f["level"] in ("red", "amber"))
        summary = f"{counts['red']} 红 {counts['amber']} 黄：{names}"
    return {
        "period": latest.get("period"),
        "period_label": latest.get("period_label"),
        "year_ago_period": (yoy or {}).get("period"),
        "flags": flags,
        "counts": counts,
        "score": scored,
        "summary": summary,
    }


def _days_flag(key: str, name: str, cur: float | None, ago: float | None,
               growing: bool, floor: float) -> dict:
    if cur is None or ago is None or ago <= 0:
        return _na(key, name, "缺少可比口径（降级源或去年无该数据）")
    ratio = cur / ago
    if cur < floor:
        # 现款现货的公司（白酒、零售）周转天数本来就只有几天，
        # 同比倍数在这种小数上会剧烈跳动，判它没有意义。
        return _flag(key, name, "ok",
                     f"{cur:.1f} 天（低于 {floor:.0f} 天，同比倍数不具参考意义）",
                     round(ratio, 4))
    if ratio < AMBER_DAYS_RATIO:
        return _flag(key, name, "ok", f"{cur:.1f} 天，同比 {ratio:.2f}×", round(ratio, 4))
    text = f"{cur:.1f} 天，同比 {ratio:.2f}×"
    if not growing:
        # 营收下滑时周转天数变长是生意变差的自然结果，不是「放宽信用换收入」。
        return _flag(key, name, "ok", text + "（营收下滑，天数变长属自然结果）",
                     round(ratio, 4))
    level = "red" if ratio >= RED_DAYS_RATIO and cur >= 60 else "amber"
    return _flag(key, name, level, text + "（营收仍在增长，天数反而变长）", round(ratio, 4))


def analyze(code: str, market: str) -> dict:
    """取数 + 判定。取数失败往上抛，由端点转成 502。"""
    ok, why = fundamentals.applicable(code, market)
    if not ok:
        return {"code": code, "market": market, "applicable": False, "reason": why,
                "flags": [], "counts": None, "summary": None}
    ind = fundamentals.fetch_indicators(code, market, periods=9)
    out = analyze_periods(ind["periods"])
    return {
        "code": code, "market": market, "applicable": True, "reason": None,
        **out,
        "source": ind["source"], "degraded": ind["degraded"],
        "notes": list(NOTES) + (["当前为降级口径：含金量/周转天数类判据不适用"]
                                if ind["degraded"] else []),
    }
