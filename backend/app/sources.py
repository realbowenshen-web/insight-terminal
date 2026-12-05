"""行情源：东财为主，腾讯兜底（换源不换代码：解析层隔离，任一源失败不影响另一源）。

铁律：
- 字段取不到就是 NULL，绝不补 0；
- 源报错如实抛出源名与原因，不伪装成"空数据"；
- WAF/拦截页（HTTP 200 但内容不是 JSON）不算"源里没有"，按源故障处理。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

import requests

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
TIMEOUT = 10


class SourceError(Exception):
    """源故障：网络、HTTP 错误、或返回了拦截页/非预期结构。"""

    def __init__(self, source: str, reason: str):
        self.source = source
        super().__init__(f"[{source}] {reason}")


@dataclass
class KlineRow:
    date: str
    open: float | None
    close: float | None
    high: float | None
    low: float | None
    volume: float | None
    amount: float | None


def parse_symbol(raw: str) -> tuple[str, str]:
    """'sh600519' / '600519' / 'sz000001' -> (code, market)。不认识就报错，不猜。"""
    s = raw.strip().lower()
    m = re.fullmatch(r"(sh|sz|bj)?(\d{6})", s)
    if not m:
        raise ValueError(f"无法识别的代码: {raw!r}（支持 6 位数字或 sh/sz/bj 前缀）")
    pfx, code = m.group(1), m.group(2)
    if pfx:
        return code, pfx
    if code[0] in "69":
        return code, "sh"
    if code[0] in "03":
        return code, "sz"
    if code[0] in "48":
        return code, "bj"
    raise ValueError(f"无法推断市场前缀: {code}（请带 sh/sz/bj 前缀）")


def _num(s) -> float | None:
    """源给空串/占位符一律 None，不补 0。"""
    if s is None:
        return None
    t = str(s).strip()
    if t in ("", "-", "null", "None", "0.00-"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def fetch_eastmoney(code: str, market: str, limit: int = 500) -> list[KlineRow]:
    """东财 push2his 日K，前复权。HTTP 200 但非 JSON（WAF 拦截页）按 SourceError 处理。"""
    secid = ("1." if market == "sh" else "0." if market == "sz" else "2.") + code
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    params = {
        "secid": secid,
        "fields1": "f1",
        "fields2": "f51,f52,f53,f54,f55,f56,f57",
        "klt": "101",
        "fqt": "1",
        "beg": "20230101",
        "end": "20500101",
        "lmt": str(limit),
    }
    try:
        r = requests.get(url, params=params, timeout=TIMEOUT,
                         headers={"User-Agent": UA})
    except requests.RequestException as e:
        raise SourceError("eastmoney", f"网络失败: {e}") from None
    if r.status_code != 200:
        raise SourceError("eastmoney", f"HTTP {r.status_code}")
    try:
        data = r.json()
    except (json.JSONDecodeError, ValueError):
        raise SourceError("eastmoney", "返回非 JSON（疑似拦截页），按源故障处理") from None
    if not isinstance(data, dict) or "data" not in data:
        raise SourceError("eastmoney", f"报文结构不符: {str(data)[:120]}")
    klines = (data.get("data") or {}).get("klines") or []
    rows: list[KlineRow] = []
    for line in klines:
        parts = line.split(",")
        # f51日期,f52开,f53收,f54高,f55低,f56量,f57额
        rows.append(KlineRow(parts[0], _num(parts[1:2][0] if len(parts) > 1 else None),
                             _num(parts[2]) if len(parts) > 2 else None,
                             _num(parts[3]) if len(parts) > 3 else None,
                             _num(parts[4]) if len(parts) > 4 else None,
                             _num(parts[5]) if len(parts) > 5 else None,
                             _num(parts[6]) if len(parts) > 6 else None))
    return rows


def fetch_tencent(code: str, market: str, limit: int = 500) -> list[KlineRow]:
    """腾讯日K前复权，兜底源。"""
    sym = f"{market}{code}"
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    params = {"param": f"{sym},day,,,{limit},qfq"}
    try:
        r = requests.get(url, params=params, timeout=TIMEOUT,
                         headers={"User-Agent": UA})
    except requests.RequestException as e:
        raise SourceError("tencent", f"网络失败: {e}") from None
    if r.status_code != 200:
        raise SourceError("tencent", f"HTTP {r.status_code}")
    try:
        data = r.json()
    except (json.JSONDecodeError, ValueError):
        raise SourceError("tencent", "返回非 JSON（疑似拦截页），按源故障处理") from None
    node = (data.get("data") or {}).get(sym) or {}
    lines = node.get("qfqday") or node.get("day") or []
    rows: list[KlineRow] = []
    for p in lines:
        # [date, open, close, high, low, volume, ...]
        rows.append(KlineRow(str(p[0]), _num(p[1] if len(p) > 1 else None),
                             _num(p[2]) if len(p) > 2 else None,
                             _num(p[3]) if len(p) > 3 else None,
                             _num(p[4]) if len(p) > 4 else None,
                             _num(p[5]) if len(p) > 5 else None,
                             _num(p[6]) if len(p) > 6 else None))
    if not rows:
        raise SourceError("tencent", "返回空行集，按源故障处理")
    return rows


def fetch_kline_daily(code: str, market: str, limit: int = 500):
    """回退链：东财 -> 腾讯。返回 (rows, source)。两源全挂才失败，失败如实带两源原因。"""
    errors: list[str] = []
    try:
        return fetch_eastmoney(code, market, limit), "eastmoney"
    except SourceError as e:
        errors.append(str(e))
    try:
        return fetch_tencent(code, market, limit), "tencent"
    except SourceError as e:
        errors.append(str(e))
    raise SourceError("all", "；".join(errors))
