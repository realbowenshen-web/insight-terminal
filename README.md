# 洞见终端（Insight Terminal）

自托管、本地优先的 A 股投研工作台。与移动端「洞见财富」分工独立：
桌面端做重计算与深研究，移动端做随身监控与推送。

**规划文档见母项目 `fund_monitor_mobile/docs/桌面平台规划-洞见终端.md`。**

## 定位

- 专业盯盘、数据汇总分析、择时、选基选股的综合性平台
- 不荐股、不预测；数据缺失如实显示（null 不补 0）；同屏数字同源；截断可见

## 技术形态

- **Tauri v2** 桌面壳（Mac + Windows，自带签名更新通道）
- **FastAPI + DuckDB** 本机服务（sidecar，127.0.0.1:17877），数据落用户数据目录
- 数据源：东财 → 腾讯回退链；WAF 拦截页按源故障处理，不伪装空数据

## 闭环（实战定义）

数据采集 → 汇总分析 → 选股/选基 → 择时信号 → 回测验证 → 盯盘触发 → 复盘归因 → 修正策略

## 更新机制（远程用户零维护）

- 打 tag `v*` → GitHub Actions 自动出 **Windows x64 + macOS Apple Silicon** 包 → 签名上传 Releases（含 latest.json）
- Intel Mac 不在矩阵内（`macos-13` runner 无限期排队，实测把整轮拖成永久 queued）；需要时在本机 Intel Mac 直接 `npm run tauri build`
- 用户端启动/收盘后各查一次更新，静默下载、一键重启完成升级
- 程序目录与数据目录分离：升级不碰用户数据
- 版本签名密钥在仓库 Secrets（TAURI_SIGNING_PRIVATE_KEY / _PASSWORD）

## 本地开发（Mac）

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
.venv/bin/python -m pytest backend/tests -q     # 后端门禁
npm install
npm run build                                   # 前端门禁
bash scripts/build_sidecar.sh                   # 打本地 sidecar
npm run tauri dev                               # 起 Tauri（sidecar + 前端）
```

## 工程

- DuckDB 迁移框架（版本化、单迁移事务、幂等、失败即停）
- 桌面壳 + Rust 侧真正启动 sidecar（退出 kill）+ 前端健康轮询 + 单实例
- 更新通道闭环：`createUpdaterArtifacts` 产 `.sig` → `latest.json` → 前端检查/下载/重启
- 版本号四处同步门禁：`python3 scripts/bump_version.py --check`（含 sidecar `/health` 报的 `VERSION`）

## 发版

```bash
python3 scripts/bump_version.py 0.2.1            # 四处同步（不一致会报错）
git tag v0.2.1 && git push origin v0.2.1        # CI 自动构建三平台并发 Release
```

## 功能（v0.2.0）

七个视图，后端 20 个接口，全部打进同一个本机 sidecar：

| 板块 | 能力 |
|---|---|
| 市场总览 | 6 大指数、情绪温度（0-100 + 建议）、涨跌家数/涨跌停、行业/概念板块、涨跌幅榜、场内 ETF |
| 自选池 | 本机 DuckDB 存储、30 秒自动刷报价、批量一次取（同屏同源） |
| 个股详情 | 报价 12 项 + 日K（60/120/250/500）+ 20 项指标 + 8 策略当前信号 |
| 选股器 | 4 套预设 + 10 个条件；两段式：全市场快照粗筛 → 候选池拉日K认形态 |
| 策略回测 | 8 策略、参数可调、A 股约束（T+1/一字板/佣金/印花税/过户费/滑点）、样本内外、基准对照 |
| 择时 | 市场情绪温度 + 6 指数 × 8 策略多空票数 |
| 诊断 | 8 项数据源逐项自检 + 版本 + 数据路径 + 口径边界 |

技术要点：

- **跨厂商兜底**：日K 东财→腾讯；全市场/板块/基金 东财→新浪。用了哪个源、缺了哪些字段，写在响应里也写在界面上。
- **数据铁律**：缺失=`null` 绝不补 0；同屏并列数字必须同源；截断必须可见（`total/returned/truncated`）。
- **口径内建**：回测在收盘产生信号、**次日开盘**成交（避免未来函数）；一字板不成交；买不起一手会明确告警。
- **后端单测 50 条**，其中 7 条覆盖回测约束；关键守卫做过**牙齿自检**（改回缺陷形态确证报红）。
- 前端零图表依赖：蜡烛图/权益曲线是手写 SVG，缺口断笔不连直线。

详见 `docs/P1-交付记录.md`（数据地基）与 `docs/P2-平台功能.md`（平台功能与验收证据）。

## 诊断

```bash
# 只查更新通道（下载+验签，不安装）——客户机排查「为什么收不到更新」用这个
InsightTerminal.exe --self-check
```

## 已知边界

- Intel Mac 包不在 CI 矩阵（`macos-13` runner 无限期排队），需要时在 Intel 机本机构建
- 未购买代码签名证书：Windows SmartScreen / macOS Gatekeeper 首次需手动放行一次
- `--self-check` 验证到「下载+验签」，安装与重启由 tauri-plugin-updater 内置逻辑完成
