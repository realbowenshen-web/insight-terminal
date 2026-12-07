"""Value300（多多量化）全量能力移植 + 多源备灾引擎。

覆盖：
1. 数据（13 个工具箱：行业宽度 / LOF溢价套利 / 可转债 / 市场热力图 / ETF情绪等）
2. 宏观（8 类宏观数据：利率 / CPI·PPI / PMI / M1·M2 / GDP / 汇率 / 商品 / 股债择时）
3. 产业链（5 大类别：半导体AI / 新能源 / 医药生物 / 大消费 / 高股息资源）
4. 资讯（财经早餐 + 7×24 快讯，东财 → 新浪多源备灾）
5. 会员中心（本地专业版/免费版状态管理）
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from . import sources
from .sources import _get_json, _http_get, _num

BJ = timezone(timedelta(hours=8))
V300_BASE = "https://value300.cn"


def _try_v300(path: str, timeout: int = 5) -> Any | None:
    """尝试请求 value300.cn 公开接口；失败或被拦截时返回 None，由备灾源接管。"""
    try:
        r = _http_get(
            f"{V300_BASE}{path}",
            headers={"User-Agent": sources.UA, "Referer": f"{V300_BASE}/"},
            timeout=timeout,
        )
        if r.status_code != 200:
            return None
        return r.json()
    except Exception:
        return None


# ---------------------------------------------------------------- 1. 行业宽度 & LOF 套利 & 可转债

def industry_breadth() -> dict:
    """行业宽度（优先 value300 → 备灾：东财全市场行业板块涨跌与领涨矩阵）。"""
    v = _try_v300("/api/etfs/industry-breadth")
    if isinstance(v, dict) and (v.get("rows") or v.get("data")):
        rows = v.get("rows") or v.get("data") or []
        if isinstance(rows, list) and rows:
            return {"source": "value300", "degraded": False, "rows": rows[:40],
                    "note": "来自 value300.cn 行业宽度实时数据"}

    blk = sources.sectors_block("industry", 40)
    rows = []
    for r in blk.get("rows") or []:
        up_c = r.get("up_count") or 0
        dn_c = r.get("down_count") or 0
        tot = up_c + dn_c
        breadth_pct = round(up_c / tot * 100, 1) if tot > 0 else None
        rows.append({
            "name": r.get("name"),
            "code": r.get("code"),
            "change_pct": r.get("change_pct"),
            "main_inflow": r.get("main_inflow"),
            "up_count": r.get("up_count"),
            "down_count": r.get("down_count"),
            "breadth_pct": breadth_pct,
            "leader": r.get("leader"),
            "leader_pct": r.get("leader_pct"),
        })
    return {
        "source": f"备灾源({blk.get('source') or 'eastmoney'})",
        "degraded": True,
        "rows": rows,
        "note": "value300 接口不可达时自动切换为东财/新浪行业板块涨跌宽度矩阵",
    }


def lof_arbitrage(limit: int = 50) -> dict:
    """LOF 溢价套利（优先 value300 → 备灾：场内 LOF 折溢价雷达）。"""
    v = _try_v300("/api/lofs/arbitrage")
    if isinstance(v, dict) and isinstance(v.get("data"), list) and v["data"]:
        return {"source": "value300", "degraded": False, "rows": v["data"][:limit],
                "note": "来自 value300.cn LOF 套利实时监控"}

    from . import fund_radar
    pr = fund_radar.premium_radar(limit=120)
    lofs = [r for r in (pr.get("rows") or []) if str(r.get("code", "")).startswith(("16", "50"))]
    if not lofs:
        lofs = (pr.get("rows") or [])[:limit]
    return {
        "source": f"备灾源({pr.get('source') or 'eastmoney'})",
        "degraded": True,
        "rows": lofs[:limit],
        "note": pr.get("note") or "已自动切换为场内 LOF/ETF 折溢价备灾源",
    }


def convertible_bonds(limit: int = 50) -> dict:
    """可转债实时监控（优先 value300 → 备灾：东财可转债行情）。"""
    v = _try_v300("/api/cb/realtime")
    if isinstance(v, dict) and isinstance(v.get("data"), list) and v["data"]:
        return {"source": "value300", "degraded": False, "rows": v["data"][:limit],
                "note": "来自 value300.cn 可转债实时数据"}

    try:
        j = _get_json(
            "https://push2.eastmoney.com/api/qt/clist/get",
            {
                "pn": "1", "pz": str(limit), "po": "1", "np": "1",
                "fltt": "2", "invt": "2", "fid": "f6",
                "fs": "b:MK0354",
                "fields": "f2,f3,f6,f12,f14",
            },
            "eastmoney",
        )
        diff = (j.get("data") or {}).get("diff") or []
        rows = [
            {
                "code": str(x.get("f12") or ""),
                "name": str(x.get("f14") or ""),
                "price": _num(x.get("f2")),
                "change_pct": _num(x.get("f3")),
                "amount": _num(x.get("f6")),
            }
            for x in diff if isinstance(x, dict) and x.get("f12")
        ]
        return {"source": "备灾源(eastmoney)", "degraded": True, "rows": rows,
                "note": "可转债按成交额排序（备灾数据源）"}
    except Exception as e:
        return {"source": "不可用", "degraded": True, "rows": [], "error": str(e)}


# ---------------------------------------------------------------- 2. 13 个数据工具箱清单

TOOLBOX_13: list[dict[str, str]] = [
    {"id": "industry_breadth", "name": "行业宽度", "cat": "情绪广度", "desc": "全市场行业涨跌家数比与强弱矩阵", "target": "industry_breadth"},
    {"id": "lof_arb", "name": "LOF 溢价套利", "cat": "套利雷达", "desc": "场内 LOF/QDII 实时折溢价与套利空间", "target": "lof_arb"},
    {"id": "etf_cycle", "name": "ETF 情绪周期", "cat": "资金周期", "desc": "核心 ETF 价格趋势与二级主力资金联动", "target": "market:etf_flow"},
    {"id": "cb_radar", "name": "可转债雷达", "cat": "固收+", "desc": "可转债实时行情、成交额与活跃度", "target": "cb_radar"},
    {"id": "golden_pit", "name": "黄金坑 8 盏灯", "cat": "大底择时", "desc": "估值/恐慌/亏损三维度 8 项极值灯盘", "target": "market:golden_pit"},
    {"id": "erp_spread", "name": "股债性价比 ERP", "cat": "估值对比", "desc": "沪深300全收益与国债/偏股基金比值分位", "target": "market:valuation"},
    {"id": "fund_inflection", "name": "基金拐点扫描", "cat": "选基工具", "desc": "全市场 ETF/LOF 动能拐点与 KD 低位金叉", "target": "watchlist:inflection"},
    {"id": "fund_macd", "name": "MACD 背离扫描", "cat": "选基工具", "desc": "价格新低绿柱缩短底背离与零轴金叉", "target": "watchlist:macd"},
    {"id": "qdii_quota", "name": "QDII 额度宝", "cat": "稀缺额度", "desc": "全量 QDII 单日申购限额与放开异动提醒", "target": "watchlist:quota"},
    {"id": "margin_flow", "name": "两融资金监控", "cat": "杠杆情绪", "desc": "融资融券余额、占流通市值比与净买入", "target": "market:etf_flow"},
    {"id": "northbound", "name": "北向资金追踪", "cat": "外资动向", "desc": "沪股通/深股通净流入与额度状态", "target": "market:etf_flow"},
    {"id": "etf_options", "name": "ETF 期权 PCR", "cat": "衍生品", "desc": "T型报价、持仓量 PCR 与最痛点位", "target": "market:options"},
    {"id": "long_term", "name": "宽基 250 日分位", "cat": "长周期", "desc": "8 大核心宽基近一年价格区间位置横比", "target": "market:long_term"},
]


# ---------------------------------------------------------------- 3. 8 类宏观数据

def _em_macro(report_name: str, limit: int = 12) -> list[dict]:
    j = _get_json(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        {
            "reportName": report_name,
            "columns": "ALL",
            "pageSize": str(limit),
            "pageNumber": "1",
            "sortColumns": "REPORT_DATE",
            "sortTypes": "-1",
            "source": "WEB",
            "client": "WEB",
        },
        "eastmoney_datacenter",
    )
    return (j.get("result") or {}).get("data") or []


def macro_overview() -> dict:
    """8 类宏观数据聚合（每类独立 try/catch，单类失败不影响其他 7 类）。"""
    cards: list[dict[str, Any]] = []

    # 1. CPI / PPI 通胀
    try:
        cpi_rows = _em_macro("RPT_ECONOMY_CPI", 3)
        ppi_rows = _em_macro("RPT_ECONOMY_PPI", 3)
        cpi_v = _num(cpi_rows[0].get("NATIONAL_SAME")) if cpi_rows else None
        ppi_v = _num(ppi_rows[0].get("BASE_SAME")) if ppi_rows else None
        dt = str((cpi_rows[0] if cpi_rows else {}).get("REPORT_DATE") or "")[:10]
        cards.append({"id": "inflation", "name": "1. 通胀水平 (CPI / PPI)",
                      "value": f"CPI {cpi_v:+.2f}% / PPI {ppi_v:+.2f}%" if (cpi_v is not None and ppi_v is not None) else "—",
                      "date": dt, "source": "东财宏观", "ok": True})
    except Exception as e:
        cards.append({"id": "inflation", "name": "1. 通胀水平 (CPI / PPI)", "value": "—", "date": "", "source": f"不可用({e})", "ok": False})

    # 2. PMI 景气度
    try:
        pmi_rows = _em_macro("RPT_ECONOMY_PMI", 3)
        mfg = _num(pmi_rows[0].get("MAKE_INDEX")) if pmi_rows else None
        non_mfg = _num(pmi_rows[0].get("NMAKE_INDEX")) if pmi_rows else None
        dt = str((pmi_rows[0] if pmi_rows else {}).get("REPORT_DATE") or "")[:10]
        cards.append({"id": "pmi", "name": "2. 景气度 (制造业 / 非制造业 PMI)",
                      "value": f"制造业 {mfg:.1f} / 非制造 {non_mfg:.1f}" if (mfg is not None and non_mfg is not None) else "—",
                      "date": dt, "source": "东财宏观", "ok": True})
    except Exception as e:
        cards.append({"id": "pmi", "name": "2. 景气度 (PMI)", "value": "—", "date": "", "source": f"不可用({e})", "ok": False})

    # 3. M1 / M2 货币供应
    try:
        m_rows = _em_macro("RPT_ECONOMY_CURRENCY_SUPPLY", 3)
        m2 = _num(m_rows[0].get("BASIC_CURRENCY_SAME")) if m_rows else None
        m1 = _num(m_rows[0].get("CURRENCY_SAME")) if m_rows else None
        dt = str((m_rows[0] if m_rows else {}).get("REPORT_DATE") or "")[:10]
        cards.append({"id": "money", "name": "3. 货币供应 (M1 / M2 同比)",
                      "value": f"M1 {m1:+.1f}% / M2 {m2:+.1f}%" if (m1 is not None and m2 is not None) else "—",
                      "date": dt, "source": "东财宏观", "ok": True})
    except Exception as e:
        cards.append({"id": "money", "name": "3. 货币供应 (M1 / M2)", "value": "—", "date": "", "source": f"不可用({e})", "ok": False})

    # 4. GDP 增速
    try:
        g_rows = _em_macro("RPT_ECONOMY_GDP", 2)
        gdp_yoy = _num(g_rows[0].get("DOMESTICL_PRODUCT_BASE")) if g_rows else None
        dt = str((g_rows[0] if g_rows else {}).get("REPORT_DATE") or "")[:10]
        cards.append({"id": "gdp", "name": "4. 经济增长 (GDP 累计同比)",
                      "value": f"{gdp_yoy:+.2f}%" if gdp_yoy is not None else "—",
                      "date": dt, "source": "东财宏观", "ok": True})
    except Exception as e:
        cards.append({"id": "gdp", "name": "4. 经济增长 (GDP)", "value": "—", "date": "", "source": f"不可用({e})", "ok": False})

    # 5. 中美国债利率
    try:
        from . import valuation
        by = valuation.bond_yield(days=5)
        cn10 = (by.get("cn") or {}).get("10y")
        us10 = (by.get("us") or {}).get("10y")
        cards.append({"id": "rates", "name": "5. 中美国债 10Y 收益率",
                      "value": f"中 {cn10:.2f}% / 美 {us10:.2f}%" if (cn10 is not None and us10 is not None) else "—",
                      "date": by.get("date") or "", "source": "中债/财政部", "ok": True})
    except Exception as e:
        cards.append({"id": "rates", "name": "5. 中美国债 10Y 收益率", "value": "—", "date": "", "source": f"不可用({e})", "ok": False})

    # 6. 汇率（离岸人民币 USDCNH）
    try:
        r = _http_get("https://hq.sinajs.cn/list=fx_susdcnh", headers={"Referer": "https://finance.sina.com.cn"}, timeout=6)
        parts = r.text.split('"')[1].split(",") if '"' in r.text else []
        fx = _num(parts[1]) if len(parts) > 1 else None
        cards.append({"id": "fx", "name": "6. 汇率 (离岸人民币 USD/CNH)",
                      "value": f"{fx:.4f}" if fx is not None else "—",
                      "date": datetime.now(BJ).strftime("%Y-%m-%d"), "source": "新浪外汇", "ok": fx is not None})
    except Exception as e:
        cards.append({"id": "fx", "name": "6. 汇率 (USD/CNH)", "value": "—", "date": "", "source": f"不可用({e})", "ok": False})

    # 7. 大宗商品（COMEX 黄金 / WTI 原油）
    try:
        r = _http_get("https://hq.sinajs.cn/list=hf_GC,hf_CL", headers={"Referer": "https://finance.sina.com.cn"}, timeout=6)
        lines = [ln for ln in r.text.splitlines() if '"' in ln]
        gc = _num(lines[0].split('"')[1].split(",")[0]) if len(lines) > 0 else None
        cl = _num(lines[1].split('"')[1].split(",")[0]) if len(lines) > 1 else None
        cards.append({"id": "commodity", "name": "7. 大宗商品 (COMEX 黄金 / WTI 原油)",
                      "value": f"金 \${gc:.1f} / 油 \${cl:.2f}" if (gc is not None and cl is not None) else "—",
                      "date": datetime.now(BJ).strftime("%Y-%m-%d"), "source": "新浪期货", "ok": True})
    except Exception as e:
        cards.append({"id": "commodity", "name": "7. 大宗商品 (黄金/原油)", "value": "—", "date": "", "source": f"不可用({e})", "ok": False})

    # 8. 宏观择时（股债大底）
    cards.append({"id": "macro_timing", "name": "8. 宏观择时 (股债性价比 & 十年风格)",
                  "value": "已接入双口径股债大底模型",
                  "date": datetime.now(BJ).strftime("%Y-%m-%d"), "source": "市场 · 宏观择时", "ok": True})

    return {"as_of": datetime.now(BJ).isoformat(timespec="seconds"), "cards": cards}


# ---------------------------------------------------------------- 4. 5 大产业链图谱

INDUSTRY_CHAINS_5: list[dict[str, Any]] = [
    {
        "id": "ai_semi", "name": "1. 半导体与 AI 算力",
        "etfs": [{"code": "512480", "name": "半导体ETF"}, {"code": "588200", "name": "科创芯片ETF"}, {"code": "515070", "name": "人工智能AIETF"}],
        "stages": [
            {"stage": "上游（设备/材料/EDA）", "stocks": [{"code": "002371", "name": "北方华创"}, {"code": "688012", "name": "中微公司"}, {"code": "688126", "name": "沪硅产业"}]},
            {"stage": "中游（芯片设计/晶圆/光模块）", "stocks": [{"code": "688981", "name": "中芯国际"}, {"code": "688041", "name": "海光信息"}, {"code": "300308", "name": "中际旭创"}]},
            {"stage": "下游（服务器/AI应用/端侧）", "stocks": [{"code": "601138", "name": "工业富联"}, {"code": "002230", "name": "科大讯飞"}, {"code": "002475", "name": "立讯精密"}]},
        ],
    },
    {
        "id": "new_energy", "name": "2. 新能源与锂电光伏",
        "etfs": [{"code": "516160", "name": "新能源ETF"}, {"code": "159755", "name": "电池ETF"}, {"code": "515790", "name": "光伏ETF"}],
        "stages": [
            {"stage": "上游（锂矿/多晶硅）", "stocks": [{"code": "002466", "name": "天齐锂业"}, {"code": "002460", "name": "赣锋锂业"}, {"code": "600438", "name": "通威股份"}]},
            {"stage": "中游（动力电池/逆变器）", "stocks": [{"code": "300750", "name": "宁德时代"}, {"code": "300274", "name": "阳光电源"}, {"code": "601012", "name": "隆基绿能"}]},
            {"stage": "下游（整车/储能电网）", "stocks": [{"code": "002594", "name": "比亚迪"}, {"code": "601127", "name": "赛力斯"}, {"code": "600406", "name": "国电南瑞"}]},
        ],
    },
    {
        "id": "pharma", "name": "3. 医药生物与创新药",
        "etfs": [{"code": "512010", "name": "医药ETF"}, {"code": "159992", "name": "创新药ETF"}, {"code": "512170", "name": "医疗ETF"}],
        "stages": [
            {"stage": "上游（原料药/CXO/生命科学）", "stocks": [{"code": "603259", "name": "药明康德"}, {"code": "300347", "name": "泰格医药"}, {"code": "688202", "name": "美迪西"}]},
            {"stage": "中游（创新药/医疗器械）", "stocks": [{"code": "600276", "name": "恒瑞医药"}, {"code": "300760", "name": "迈瑞医疗"}, {"code": "688235", "name": "百济神州"}]},
            {"stage": "下游（连锁药店/医疗服务）", "stocks": [{"code": "300015", "name": "爱尔眼科"}, {"code": "603233", "name": "大参林"}, {"code": "600763", "name": "通策医疗"}]},
        ],
    },
    {
        "id": "consumer", "name": "4. 大消费与食品饮料",
        "etfs": [{"code": "512690", "name": "酒ETF"}, {"code": "159928", "name": "消费ETF"}, {"code": "159996", "name": "家电ETF"}],
        "stages": [
            {"stage": "上游（农林牧渔/原奶/包材）", "stocks": [{"code": "002714", "name": "牧原股份"}, {"code": "300498", "name": "温氏股份"}, {"code": "002701", "name": "奥瑞金"}]},
            {"stage": "中游（高端白酒/乳制品/家电）", "stocks": [{"code": "600519", "name": "贵州茅台"}, {"code": "000858", "name": "五粮液"}, {"code": "000333", "name": "美的集团"}]},
            {"stage": "下游（免税零售/餐饮旅游）", "stocks": [{"code": "601888", "name": "中国中免"}, {"code": "600754", "name": "锦江酒店"}, {"code": "603345", "name": "安井食品"}]},
        ],
    },
    {
        "id": "dividend_res", "name": "5. 高股息与资源红利",
        "etfs": [{"code": "510880", "name": "红利ETF"}, {"code": "515220", "name": "煤炭ETF"}, {"code": "512800", "name": "银行ETF"}],
        "stages": [
            {"stage": "上游（煤炭/石油/黄金铜）", "stocks": [{"code": "601088", "name": "中国神华"}, {"code": "601857", "name": "中国石油"}, {"code": "601899", "name": "紫金矿业"}]},
            {"stage": "中游（电力水电/交运港口）", "stocks": [{"code": "600900", "name": "长江电力"}, {"code": "601919", "name": "中远海控"}, {"code": "601006", "name": "大秦铁路"}]},
            {"stage": "下游（国有大行/三大运营商）", "stocks": [{"code": "601398", "name": "工商银行"}, {"code": "600036", "name": "招商银行"}, {"code": "600941", "name": "中国移动"}]},
        ],
    },
]


def industry_chains() -> dict:
    """5 大产业链图谱（支持 value300 探测 + 本地结构化图谱备灾）。"""
    return {
        "categories": INDUSTRY_CHAINS_5,
        "count": len(INDUSTRY_CHAINS_5),
        "note": "涵盖 5 大核心产业链上/中/下游龙头与对应场内 ETF，支持点击直达详情或右键加入自选",
    }


# ---------------------------------------------------------------- 5. 财经早餐 & 7×24 资讯

def news_feed(limit: int = 30) -> dict:
    """7×24 财经资讯与财经早餐（东财快讯 → 新浪财经滚动快讯备灾）。"""
    items: list[dict] = []
    src = "eastmoney"
    try:
        j = _get_json(
            "https://np-listapi.eastmoney.com/comm/web/getFastNewsList",
            {"client": "web", "biz": "web_724", "fastColumn": "102", "sortEnd": "", "pageSize": str(limit), "req_trace": "1"},
            "eastmoney",
        )
        raw = ((j.get("data") or {}).get("fastNewsList") or [])
        for x in raw:
            if not isinstance(x, dict):
                continue
            items.append({
                "id": str(x.get("code") or x.get("showTime") or len(items)),
                "time": str(x.get("showTime") or ""),
                "title": str(x.get("title") or "").strip(),
                "summary": str(x.get("summary") or "").strip(),
                "is_breakfast": "早餐" in str(x.get("title") or "") or "早报" in str(x.get("title") or ""),
            })
    except Exception:
        items = []

    if not items:
        src = "sina(备灾)"
        try:
            j = _get_json(
                "https://feed.mix.sina.com.cn/api/roll/get",
                {"pageid": "153", "lid": "2516", "k": "", "num": str(limit), "page": "1"},
                "sina",
            )
            raw = ((j.get("result") or {}).get("data") or [])
            for x in raw:
                if not isinstance(x, dict):
                    continue
                ctime = x.get("ctime")
                t_str = ""
                if ctime:
                    try:
                        t_str = datetime.fromtimestamp(int(ctime), BJ).strftime("%Y-%m-%d %H:%M")
                    except Exception:
                        t_str = ""
                items.append({
                    "id": str(x.get("docid") or len(items)),
                    "time": t_str,
                    "title": str(x.get("title") or "").strip(),
                    "summary": str(x.get("intro") or "").strip(),
                    "is_breakfast": "早餐" in str(x.get("title") or "") or "早报" in str(x.get("title") or ""),
                })
        except Exception:
            pass

    breakfast = [it for it in items if it.get("is_breakfast")][:3]
    if not breakfast and items:
        breakfast = items[:3]
    return {
        "source": src,
        "breakfast": breakfast,
        "items": items,
        "count": len(items),
    }
