"""回测引擎：A 股约束内建（T+1、涨跌停不可成交、佣金/印花税/过户费、滑点、止损止盈）。

设计原则（血的教训）：
1. **保守成交假设**：涨停价不可买入、跌停价不可卖出、开盘一字板直接不成交；
   信号在收盘产生，成交在**次日开盘**（避免"用当日收盘价买入"这种未来函数）。
2. **该亏就亏**：不为了让曲线好看而放宽约束。
3. **样本外验证内置**：train/test 分片，报告必须同时给样本内和样本外成绩。
4. **不补 0**：某日无数据则该日持仓价值按上一有效收盘计，并在结果里标注 gap 天数。

用法：
    engine = Backtester(bars, strategy_fn, cfg)
    result = engine.run()
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Sequence

from . import indicators as ind


# ---------------- 配置 ----------------

@dataclass
class CostModel:
    commission_rate: float = 0.00025   # 佣金 万2.5（双边）
    min_commission: float = 5.0        # 最低 5 元
    stamp_tax_rate: float = 0.0005     # 印花税 万5（仅卖出）
    transfer_fee_rate: float = 0.00001 # 过户费 十万分之一（沪深都收）
    slippage_bps: float = 5.0          # 滑点 5bp = 0.05%


@dataclass
class RiskConfig:
    stop_loss_pct: float | None = 0.08     # 固定止损 -8%
    take_profit_pct: float | None = 0.25   # 固定止盈 +25%
    trailing_stop_pct: float | None = None # 移动止损（自最高点回撤）
    max_position_pct: float = 1.0          # 单票最大仓位占权益比


@dataclass
class BacktestConfig:
    initial_cash: float = 100_000.0
    cost: CostModel = field(default_factory=CostModel)
    risk: RiskConfig = field(default_factory=RiskConfig)
    train_ratio: float = 0.7   # 样本内占比（前 70% 训练，后 30% 样本外）


# ---------------- 数据结构 ----------------

@dataclass
class Bar:
    date: str
    open: float
    close: float
    high: float
    low: float
    prev_close: float | None = None
    volume: float | None = None


@dataclass
class Trade:
    date: str
    action: str          # buy / sell
    price: float
    shares: int
    amount: float
    fee: float
    reason: str          # signal / stop_loss / take_profit / trailing / eod
    pnl: float | None = None   # 卖出时结算的盈亏（已扣费）


@dataclass
class BacktestResult:
    equity_curve: list[dict]
    trades: list[Trade]
    stats: dict
    oos_stats: dict | None = None
    warnings: list[str] = field(default_factory=list)
    #: 因"买不起一手"而没成交的信号次数，以及观察到的一手成本。
    #: 单给一句告警文字，前端没法一键把本金调到够用 —— 用户只能读完再去改输入框，
    #: 而"结果全是 0 笔成交"本身看起来像策略没信号，很容易被误读。
    lot_blocked: int = 0
    min_lot_cost: float = 0.0
    #: 让"一手买得起"所需的**初始本金**。它不等于一手成本：策略按权重下单时
    #: budget = 现金 × 权重 × 单票上限，权重 0.3 的策略要 3 倍本金才买得起同一手。
    #: 只报"一手 15 万"会让用户把本金调到 15 万后依然零成交 —— 那比不提示更伤人。
    lot_cash_needed: float = 0.0


# ---------------- 涨跌停判定 ----------------

def _limit_pct(code: str) -> float:
    """A 股涨跌停幅度：ST 5%、创业板/科创板 20%、北交所 30%、其余 10%。
    这里无法识别 ST（需名称），保守按板块给；ST 由调用方通过 code 前缀无法判断，
    因此按 10% 处理并记 warning——宁可低估收益，不可高估。"""
    if code.startswith(("300", "301", "688")):
        return 0.20
    if code.startswith(("8", "4")):
        return 0.30
    return 0.10


def _limit_price(prev_close: float, pct: float, up: bool) -> float:
    raw = prev_close * (1 + pct if up else 1 - pct)
    return round(raw, 2)


# ---------------- 策略签名 ----------------

# 策略函数：接收历史 bar 序列与当前位置，返回目标仓位比例 0~1
StrategyFn = Callable[[Sequence[Bar], int, dict], float]


# ---------------- 一手成本的告警文案 ----------------

def _lot_warning(blocked: int, min_lot: float, need: float, cash: float,
                 bought: bool) -> str:
    """"买不起一手"要说清是**哪一种**，因为两种的解法完全不同。

    - 一笔都没成交：本金不够，把本金调到 `need` 就能跑出结果；
    - 已经成交过：本金够用，被挡的是"卖出后价格上行，手里的现金接不上一手"。
      这时再劝用户加本金是误导 —— 加了会改变复利路径，等于换一道题重做。
    """
    if bought:
        return (f"另有 {blocked} 次信号因当时现金不足一手未成交"
                f"（卖出后价格上行，现金接不上一手）；已成交部分的统计不受影响。")
    return (f"共 {blocked} 次信号因资金不足一手未成交：该股一手约 "
            f"¥{min_lot:,.0f} 起，初始资金仅 ¥{cash:,.0f}。"
            f"把初始资金调到 ¥{need:,.0f} 以上再回测，否则结果只是空仓对照。")


# ---------------- 引擎 ----------------

class Backtester:
    def __init__(self, code: str, bars: Sequence[Bar], strategy: StrategyFn,
                 cfg: BacktestConfig | None = None):
        self.code = code
        self.bars = list(bars)
        self.strategy = strategy
        self.cfg = cfg or BacktestConfig()
        self.warnings: list[str] = []
        self.limit_pct = _limit_pct(code)

    # ---- 费用 ----
    def _buy_fee(self, amount: float) -> float:
        c = self.cfg.cost
        return max(amount * c.commission_rate, c.min_commission) + amount * c.transfer_fee_rate

    def _sell_fee(self, amount: float) -> float:
        c = self.cfg.cost
        return (max(amount * c.commission_rate, c.min_commission)
                + amount * self.cfg.cost.stamp_tax_rate
                + amount * c.transfer_fee_rate)

    def _fill_price(self, price: float, side: str) -> float:
        """滑点：买入抬价、卖出压价。"""
        s = self.cfg.cost.slippage_bps / 10000
        return price * (1 + s) if side == "buy" else price * (1 - s)

    def run(self) -> BacktestResult:
        bars = self.bars
        if len(bars) < 60:
            raise ValueError(f"数据不足：只有 {len(bars)} 根，至少需要 60 根")

        cfg = self.cfg
        cash = cfg.initial_cash
        shares = 0
        entry_price = 0.0
        highest_since_entry = 0.0
        buy_date: str | None = None
        pending: dict | None = None     # 次日待执行的动作
        trades: list[Trade] = []
        equity_curve: list[dict] = []
        gap_days = 0
        last_close: float | None = None
        lot_blocked = 0                 # 资金不足一手而未成交的次数
        min_lot_cost = 0.0              # 观察到的最低"一手成本"，用于写清原因
        lot_cash_needed = 0.0           # 要买得起这一手，初始本金至少多少

        n = len(bars)
        split_idx = int(n * cfg.train_ratio)

        for i, bar in enumerate(bars):
            prev_close = bar.prev_close or (bars[i - 1].close if i > 0 else None)

            # ---- 1. 执行昨日挂单（次日开盘成交，避免未来函数）----
            if pending is not None:
                side = pending["side"]
                can_trade = True
                if prev_close:
                    up_lim = _limit_price(prev_close, self.limit_pct, True)
                    dn_lim = _limit_price(prev_close, self.limit_pct, False)
                    # 一字板：开盘即封死，无法成交
                    if bar.open >= up_lim - 0.005 and bar.high <= up_lim + 0.005:
                        can_trade = False
                        self._warn(f"{bar.date} 一字涨停，{side} 未成交（保守假设）")
                    elif bar.open <= dn_lim + 0.005 and bar.low >= dn_lim - 0.005:
                        can_trade = False
                        self._warn(f"{bar.date} 一字跌停，{side} 未成交（保守假设）")

                if can_trade:
                    if side == "buy":
                        price = self._fill_price(bar.open, "buy")
                        budget = cash * pending.get("weight", 1.0) * cfg.risk.max_position_pct
                        # A 股按手（100 股）交易
                        raw_shares = int(budget / price // 100) * 100
                        while raw_shares > 0:
                            amt = raw_shares * price
                            fee = self._buy_fee(amt)
                            if amt + fee <= cash:
                                break
                            raw_shares -= 100
                        if raw_shares > 0:
                            amt = raw_shares * price
                            fee = self._buy_fee(amt)
                            cash -= amt + fee
                            shares += raw_shares
                            entry_price = price
                            highest_since_entry = bar.high or price
                            buy_date = bar.date
                            trades.append(Trade(bar.date, "buy", round(price, 3),
                                                raw_shares, round(amt, 2), round(fee, 2),
                                                pending.get("reason", "signal")))
                        else:
                            # 买不起一手（如 1500 元的股 × 100 股 = 15 万 > 10 万本金）。
                            # 必须记账并告知，否则用户看到"零成交"会以为策略坏了。
                            lot_blocked += 1
                            lot = price * 100
                            min_lot_cost = lot if min_lot_cost == 0 else min(min_lot_cost, lot)
                            # 一手要花多少钱 ≠ 本金要多少钱：下单金额被
                            # `现金 × 权重 × 单票上限` 卡着，权重 0.3 的策略
                            # 得有 3 倍本金才买得起同一手。这里按同一公式反推。
                            ratio = pending.get("weight", 1.0) * cfg.risk.max_position_pct
                            if ratio > 0:
                                need = (lot + self._buy_fee(lot)) / ratio
                                # 向上取整到百元再留一百元余量：滑点会让实际成交价
                                # 高于这里算的价，"刚好够"等于买不起 —— 用户照着
                                # 按钮上的数字改完还是零成交，这个提示就成了假答案。
                                need = math.ceil(need / 100.0) * 100 + 100
                                # 取**最大**而不是最小：一轮回测里价格会变，取最小
                                # 只能解锁最便宜的那个买点，用户点完按钮还剩一堆
                                # "资金不足"（实测 12.54 万点完变成 13.08 万），
                                # 变成反复加钱的无底洞。取最大 = 一次点完。
                                lot_cash_needed = (need if lot_cash_needed == 0
                                                   else max(lot_cash_needed, need))
                    elif side == "sell" and shares > 0:
                        price = self._fill_price(bar.open, "sell")
                        amt = shares * price
                        fee = self._sell_fee(amt)
                        cash += amt - fee
                        pnl = (price - entry_price) * shares - fee - self._buy_fee(entry_price * shares)
                        trades.append(Trade(bar.date, "sell", round(price, 3), shares,
                                            round(amt, 2), round(fee, 2),
                                            pending.get("reason", "signal"), round(pnl, 2)))
                        shares = 0
                        entry_price = 0.0
                        highest_since_entry = 0.0
                        buy_date = None
                pending = None

            # ---- 2. 盘中止损/止盈（按当日高低点判定，保守用触发价成交）----
            if shares > 0:
                highest_since_entry = max(highest_since_entry, bar.high)
                exit_reason = None
                exit_price = None
                r = cfg.risk
                if r.stop_loss_pct is not None:
                    sl = entry_price * (1 - r.stop_loss_pct)
                    if bar.low <= sl:
                        exit_reason, exit_price = "stop_loss", min(bar.open, sl)
                if exit_reason is None and r.take_profit_pct is not None:
                    tp = entry_price * (1 + r.take_profit_pct)
                    if bar.high >= tp:
                        exit_reason, exit_price = "take_profit", max(bar.open, tp)
                if exit_reason is None and r.trailing_stop_pct is not None and highest_since_entry > 0:
                    ts = highest_since_entry * (1 - r.trailing_stop_pct)
                    if bar.low <= ts:
                        exit_reason, exit_price = "trailing", min(bar.open, ts)

                # T+1：当日买入当日不可卖
                if exit_reason and buy_date != bar.date:
                    if prev_close:
                        dn_lim = _limit_price(prev_close, self.limit_pct, False)
                        if bar.open <= dn_lim + 0.005 and bar.low >= dn_lim - 0.005:
                            self._warn(f"{bar.date} 跌停无法止损（真实风险，如实计入）")
                        else:
                            price = self._fill_price(exit_price or bar.close, "sell")
                            amt = shares * price
                            fee = self._sell_fee(amt)
                            cash += amt - fee
                            pnl = ((price - entry_price) * shares - fee
                                   - self._buy_fee(entry_price * shares))
                            trades.append(Trade(bar.date, "sell", round(price, 3), shares,
                                                round(amt, 2), round(fee, 2), exit_reason,
                                                round(pnl, 2)))
                            shares = 0
                            entry_price = 0.0
                            highest_since_entry = 0.0
                            buy_date = None

            # ---- 3. 收盘产生信号（次日执行）----
            target = self.strategy(bars, i, {"shares": shares, "entry": entry_price})
            if target is None:
                target = 0.0
            if target > 0 and shares == 0:
                pending = {"side": "buy", "weight": target, "reason": "signal"}
            elif target <= 0 and shares > 0 and buy_date != bar.date:
                pending = {"side": "sell", "reason": "signal"}

            # ---- 4. 记录权益 ----
            if bar.close is None:
                gap_days += 1
                mark = last_close if last_close is not None else bar.open
            else:
                mark = bar.close
                last_close = bar.close
            equity = cash + shares * (mark or 0)
            equity_curve.append({
                "date": bar.date, "equity": round(equity, 2),
                "cash": round(cash, 2), "position_value": round(shares * (mark or 0), 2),
                "shares": shares, "in_oos": i >= split_idx,
            })

        # ---- 收尾：最后一日强制平仓（计入成本）----
        if shares > 0:
            last = bars[-1]
            price = self._fill_price(last.close, "sell")
            amt = shares * price
            fee = self._sell_fee(amt)
            cash += amt - fee
            pnl = ((price - entry_price) * shares - fee - self._buy_fee(entry_price * shares))
            trades.append(Trade(last.date, "sell", round(price, 3), shares,
                                round(amt, 2), round(fee, 2), "eod", round(pnl, 2)))
            shares = 0
            equity_curve[-1]["equity"] = round(cash, 2)
            equity_curve[-1]["cash"] = round(cash, 2)
            equity_curve[-1]["position_value"] = 0.0
            equity_curve[-1]["shares"] = 0

        stats = self._stats(equity_curve, trades, cfg.initial_cash, 0, n)
        oos_stats = None
        if 0 < split_idx < n - 1:
            oos_stats = self._slice_stats(equity_curve, trades, split_idx, n)

        if gap_days:
            self._warn(f"回测区间内共 {gap_days} 天无收盘价（按上一有效值计）")
        if lot_blocked:
            self._warn(_lot_warning(lot_blocked, min_lot_cost,
                                    lot_cash_needed or min_lot_cost,
                                    cfg.initial_cash,
                                    any(t.action == "buy" for t in trades)))

        return BacktestResult(equity_curve=equity_curve, trades=trades,
                              stats=stats, oos_stats=oos_stats,
                              warnings=list(self.warnings),
                              lot_blocked=lot_blocked,
                              min_lot_cost=round(min_lot_cost, 2),
                              lot_cash_needed=round(lot_cash_needed, 2))

    def _warn(self, msg: str) -> None:
        if msg not in self.warnings:
            self.warnings.append(msg)

    # ---- 统计 ----
    def _stats(self, curve: list[dict], trades: list[Trade], initial: float,
               start: int = 0, end: int | None = None) -> dict:
        sub = curve[start:end] if end else curve[start:]
        if not sub:
            return {}
        eq = [p["equity"] for p in sub]
        rets = [None] + [eq[i] / eq[i - 1] - 1 if eq[i - 1] else None
                         for i in range(1, len(eq))]
        sells = [t for t in trades if t.action == "sell" and t.pnl is not None]
        wins = [t for t in sells if (t.pnl or 0) > 0]
        total_return = eq[-1] / initial - 1 if initial else None
        days = len(eq)
        return {
            "total_return": _r(total_return),
            "annual_return": _r(ind.annualized_return([initial] + eq, days)),
            "max_drawdown": _r(ind.max_drawdown(eq)),
            "sharpe": _r(ind.sharpe(rets)),
            "volatility": _r(ind.volatility(rets)),
            "trade_count": len(trades),
            "round_trips": len(sells),
            "win_rate": _r(len(wins) / len(sells)) if sells else None,
            "avg_win": _r(sum(t.pnl for t in wins) / len(wins)) if wins else None,
            "avg_loss": _r(sum(t.pnl for t in sells if (t.pnl or 0) <= 0)
                           / max(1, len(sells) - len(wins))) if sells else None,
            "profit_factor": _r(_profit_factor(sells)),
            "final_equity": round(eq[-1], 2),
            "days": days,
        }

    def _slice_stats(self, curve: list[dict], trades: list[Trade],
                     split: int, n: int) -> dict:
        base = curve[split - 1]["equity"] if split > 0 else curve[0]["equity"]
        oos_trades = [t for t in trades if t.date >= curve[split]["date"]]
        return self._stats(curve, oos_trades, base, split, n)


def _r(v: float | None, nd: int = 4) -> float | None:
    return None if v is None else round(v, nd)


def _profit_factor(sells: list[Trade]) -> float | None:
    gains = sum(t.pnl for t in sells if (t.pnl or 0) > 0)
    losses = -sum(t.pnl for t in sells if (t.pnl or 0) < 0)
    if losses == 0:
        return None  # 无亏损样本时不给"无穷大"，如实 None
    return gains / losses
