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

## 发版

```bash
git tag v0.1.1 && git push origin v0.1.1        # CI 自动构建三平台并发 Release
```

## P1 已有

- DuckDB 迁移框架（版本化、失败即停、幂等）
- 日K取数（东财→腾讯回退链）+ 本地落库 + 截断可见
- 桌面壳 + Rust 侧真正启动 sidecar（退出 kill）+ 前端健康轮询
- 更新通道闭环：createUpdaterArtifacts 产 `.sig` → latest.json（tauri-action）→ 前端检查/下载/重启
- 后端冒烟测试 7 条（含拦截页、补0、幂等牙齿）

## 诊断

```bash
# 只查更新通道（下载+验签，不安装）——客户机排查「为什么收不到更新」用这个
InsightTerminal.exe --self-check
```

## 已知边界

- Intel Mac 包不在 CI 矩阵（`macos-13` runner 无限期排队），需要时在 Intel 机本机构建
- 未购买代码签名证书：Windows SmartScreen / macOS Gatekeeper 首次需手动放行一次
- `--self-check` 验证到「下载+验签」，安装与重启由 tauri-plugin-updater 内置逻辑完成
