#!/usr/bin/env node
/**
 * 界面巡检：把打包后的 dist 挂在本机静态服务上，用 headless Chrome 逐视图打开，
 * 检查四件事 —— 崩溃、空白、控制台报错、P13 新增面板到底有没有渲染出来。
 *
 * 为什么不用截图肉眼比对：这一轮的缺陷形态都是"界面有数但读法错"，
 * 截图看不出来；而"面板压根没渲染"又必须逐视图确认，所以这里既查文本长度
 * （空白），也查每个面板的标题串（接线），还要把 console.error 与未捕获异常
 * 一并收上来（React 抛错被 ErrorBoundary 接住时页面不白，但控制台有栈）。
 *
 * 用法：
 *   node scripts/ui_smoke.mjs [staticBase] [--json]
 * 前置：后端跑在 127.0.0.1:17877（前端 API_BASE 写死这个端口）。
 */
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { createReadStream, readFileSync, existsSync, statSync, mkdirSync, rmSync, appendFileSync } from "node:fs";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";

// 注意：不能用 `new URL(...).pathname` —— 它会把路径里的空格保留成 %20，
// 于是 profile 与日志被写进一个名叫 `WorkBuddy%20AI` 的假目录，真目录里
// 什么都看不到，排查时等于没有日志。必须走 fileURLToPath。
// 每次用一个新目录，不去 rm 上一次的：Chrome profile 有几百个文件，
// 批量删除会撞上沙箱的 SAFE_DELETE_BULK_CONFIRM_REQUIRED 直接把脚本杀掉，
// 表现为"巡检还没开始就退出"。旧目录交给 .gitignore + 系统临时回收。
const PROFILE = fileURLToPath(new URL(
  `../.cdp-profile-${process.pid}-${Date.now()}`, import.meta.url));

const BASE = process.argv[2] && !process.argv[2].startsWith("--")
  ? process.argv[2]
  : null;   // 没给就自己起一个静态服务，省得还要另开一个进程（那个进程还容易被回收）
const AS_JSON = process.argv.includes("--json");
const DUMP = process.argv.includes("--dump");
/** 让巡检指向另起的新后端（如 17878），而不是杀掉用户正在用的 17877 sidecar。
 *  实现是在静态服务返回 JS 时把编译进 bundle 的 127.0.0.1:17877 换掉 ——
 *  只影响本次巡检加载的页面，不碰 dist 文件，也不碰用户进程。 */
const apiPortArg = process.argv.indexOf("--api-port");
const API_PORT = apiPortArg >= 0 ? String(process.argv[apiPortArg + 1] || "17878") : null;
const PORT = 9222;

const CHROME =
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

/** 每个目标：路径 + 必须出现的串（接线证据）+ 允许的最长等待。
 *  required 里给的是面板标题的**子串**，改文案时这里要成对更新。 */
const TARGETS = [
  // 总览要拉全市场几十页快照，首个目标还要等 Chrome 预热，默认 4s 常常不够 ——
  // 给足时间，否则会偶发报「正文只有 123 字（疑似空白）」的假红。
  { name: "总览", path: "/?view=overview",
    required: ["全市场估值温度", "市场情绪", "行业板块"], wait: 8000 },
  { name: "估值", path: "/?view=valuation", required: ["估值", "分位"] },
  { name: "市场位置", path: "/?view=regime", required: ["市场位置"], wait: 10000 },
  { name: "资金面", path: "/?view=flow", required: ["资金面"] },
  {
    // P14 新增独立视图。IV/希腊字母「源方未提供」这句话必须在，
    // 不然用户会以为表里那些 '-' 是解析失败。
    name: "ETF期权", path: "/?view=options",
    required: ["ETF 期权", "PCR（持仓量）", "源方未提供"],
    snip: "PCR（持仓量）", wait: 8000,
  },
  { name: "自选池", path: "/?view=watchlist", required: ["自选"] },
  { name: "组合", path: "/?view=portfolio", required: ["组合"] },
  {
    name: "基金·场外主动",
    path: "/?view=fund&fund=of110022",
    required: ["重仓股盘中测算", "行业配置", "费率与交易"],
    snip: "重仓股盘中测算",
    wait: 6500,
  },
  {
    name: "基金·QDII",
    path: "/?view=fund&fund=of008764",
    required: ["费率与交易"],
    snip: "费率与交易",
    wait: 6500,
  },
  {
    // 「不适用」必须是一句人话，不能是空白块 —— 债券基金既没有行业配置
    // 也没有股票持仓，这两块最容易在实现里被写成 `return null`
    name: "基金·债券（不适用）",
    path: "/?view=fund&fund=of000032",
    required: ["不披露行业配置", "未披露股票持仓"],
    wait: 6500,
  },
  {
    // 场内 ETF：只有募集期认购阶梯，没有申购/赎回阶梯。这块曾经被判成
    // 「未披露」整块丢掉 —— 取到了说没有，比取不到更糟。
    name: "基金·场内ETF",
    path: "/?view=fund&fund=sh510300",
    required: ["场内买卖按券商佣金"],
    wait: 6500,
  },
  {
    // 非两融标的：源方回 success=false +「返回数据为空」，界面要说「不是标的」
    // 而不是「取数失败」
    name: "个股·非两融",
    path: "/?view=stock&symbol=603999",
    required: ["不是融资融券标的"],
    allowedErrors: ["status of 502"],
    wait: 8000,
  },
  {
    name: "个股",
    path: "/?view=stock&symbol=600519",
    required: ["财报异常信号", "业绩预告", "融资融券", "当日逐笔成交"],
    // 逐笔是东财单源，巡检连续打会临时 502；面板仍渲染、错误原文照显。
    // 白名单只针对这条资源加载 502，真崩溃/空白/缺面板照样判失败。
    allowedErrors: ["status of 502"],
    snip: "融资融券",
    wait: 8000,
  },
  { name: "选股器", path: "/?view=scanner", required: ["选股"] },
  { name: "回测", path: "/?view=backtest", required: ["回测", "多标的"] },
  { name: "择时", path: "/?view=timing", required: ["择时"] },
  // 诊断 15 项逐项打数据源，全跑完要十几秒；required 只查静态面板标题，
  // 但给足等待避免首屏骨架被误判成空白。
  { name: "诊断", path: "/?view=diag",
    required: ["数据源连通性", "口径与边界"], wait: 9000 },
];

class Cdp {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    this.handlers = new Set();
    ws.addEventListener("message", (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
      } else if (msg.method) {
        for (const h of this.handlers) h(msg);
      }
    });
    // Chrome 被系统回收 / 崩溃时 socket 会直接断开。不接管这个事件的话，
    // 已经发出去的命令永远等不到回执，Node 会在"没有待办"时以 13 退出，
    // 报一句 `Detected unsettled top-level await`，看不出真正原因。
    ws.addEventListener("close", () => {
      for (const { reject } of this.pending.values()) reject(new Error("调试连接被断开（Chrome 退出了）"));
      this.pending.clear();
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    this.ws.send(JSON.stringify(payload));
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
  }
  on(fn) {
    this.handlers.add(fn);
  }
}

async function openWs(url) {
  const ws = new WebSocket(url);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", () => reject(new Error(`连不上 ${url}`)), { once: true });
  });
  return ws;
}

async function waitForBrowser() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/version`, {
        // 沙箱有全局代理，本机回环必须绕开，否则 502
        signal: AbortSignal.timeout(800),
      });
      if (r.ok) return (await r.json()).webSocketDebuggerUrl;
    } catch {
      /* 还没起好 */
    }
    await sleep(250);
  }
  throw new Error("Chrome 调试端口 15 秒内没起来");
}

// 9222 上如果已经有一个不是本脚本起的 Chrome，接下来的 attach 会跑到
// 别人身上（上次就踩过：手工起的实例占着端口，脚本连上去后一会儿被回收，
// 报"连接被断开"却看不出根因）。这里先探一次，占着就直接说清楚。
try {
  const probe = await fetch(`http://127.0.0.1:${PORT}/json/version`, { signal: AbortSignal.timeout(600) });
  if (probe.ok) {
    console.error(`端口 ${PORT} 上已有 Chrome 在调试模式运行，先退出它再跑（pkill -f remote-debugging-port=${PORT}）`);
    process.exit(2);
  }
} catch {
  /* 空着，正常 */
}

rmSync(PROFILE, { recursive: true, force: true });
mkdirSync(PROFILE, { recursive: true });

/** 没指定外部地址时自己起静态服务。python -m http.server 那种另开进程的写法
 * 在沙箱里会被回收（表现为"页面 91 字、#root 空"——那是 Chrome 的连不上错误页，
 * 很容易误判成前端崩了），所以这里内置一个最小静态服务，随脚本生死。 */
let staticServer = null;
let baseUrl = BASE;
if (!baseUrl) {
  const dist = fileURLToPath(new URL("../dist", import.meta.url));
  if (!existsSync(join(dist, "index.html"))) {
    console.error("dist/index.html 不存在，先跑 npm run build");
    process.exit(2);
  }
  const MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".woff2": "font/woff2",
    ".png": "image/png",
  };
  staticServer = createServer((req, res) => {
    const path = decodeURIComponent(new URL(req.url, "http://x").pathname);
    let file = join(dist, normalize(path));
    if (!file.startsWith(dist)) { res.writeHead(403).end(); return; }
    if (!existsSync(file) || statSync(file).isDirectory()) file = join(dist, "index.html");
    res.writeHead(200, { "Content-Type": MIME[extname(file)] ?? "application/octet-stream" });
    if (API_PORT && extname(file) === ".js") {
      const patched = readFileSync(file, "utf-8").replace(
        /127\.0\.0\.1:17877/g, `127.0.0.1:${API_PORT}`);
      res.end(patched);
    } else {
      createReadStream(file).pipe(res);
    }
  });
  await new Promise((resolve) => staticServer.listen(0, "127.0.0.1", resolve));
  baseUrl = `http://127.0.0.1:${staticServer.address().port}`;
}

const chromeLog = fileURLToPath(new URL("../.cdp-chrome.log", import.meta.url));
const chrome = spawn(
  CHROME,
  [
    "--headless=new",
    // 这台机器的沙箱不允许 Chrome 起自己的沙箱与 GPU 子进程：日志里
    // `sandbox initialization failed: Operation not permitted` 刷屏，
    // 十几秒后 GPU 子进程连崩几次就以
    // `FATAL: GPU process isn't usable. Goodbye.` 退出整个浏览器 ——
    // 表现为"跑到一半连接被断开"，而不是启动失败，很难定位。
    "--no-sandbox",
    "--disable-gpu",
    "--disable-gpu-sandbox",
    "--disable-software-rasterizer",
    "--disable-dev-shm-usage",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-background-networking",
    "--window-size=1440,900",
    `--remote-debugging-port=${PORT}`,
    `--user-data-dir=${PROFILE}`,
    "about:blank",
  ],
  {
    stdio: ["ignore", "ignore", "pipe"],
    env: { ...process.env, NO_PROXY: "127.0.0.1,localhost", no_proxy: "127.0.0.1,localhost" },
  },
);
chrome.stderr.on("data", (b) => appendFileSync(chromeLog, b));

const cleanup = () => {
  try { chrome.kill("SIGKILL"); } catch { /* 已退出 */ }
  try { staticServer?.close(); } catch { /* 已关 */ }
  try { rmSync(PROFILE, { recursive: true, force: true }); } catch { /* 模块缓存占用 */ }
};

let failures = 0;
const rows = [];

try {
  const wsUrl = await waitForBrowser();
  const cdp = new Cdp(await openWs(wsUrl));

  let log = [];
  cdp.on((msg) => {
    if (msg.method === "Runtime.consoleAPICalled" && ["error", "assert"].includes(msg.params.type)) {
      log.push("console." + msg.params.type + ": " +
        msg.params.args.map((a) => a.value ?? a.description ?? a.type).join(" ").slice(0, 300));
    } else if (msg.method === "Runtime.exceptionThrown") {
      const d = msg.params.exceptionDetails;
      log.push("未捕获异常: " + (d.exception?.description ?? d.text).slice(0, 300));
    } else if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") {
      log.push("log: " + msg.params.entry.text.slice(0, 300));
    }
  });

  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  for (const m of ["Page.enable", "Runtime.enable", "Log.enable"]) {
    await cdp.send(m, {}, sessionId);
  }

  for (const t of TARGETS) {
    log = [];
    const url = baseUrl + t.path;
    await cdp.send("Page.navigate", { url }, sessionId);
    // 等 load，再等数据：视图内是并行请求 + 骨架屏，固定等比猜网络空闲稳
    for (let i = 0; i < 40; i++) {
      const st = await cdp.send(
        "Runtime.evaluate",
        { expression: "document.readyState", returnByValue: true },
        sessionId,
      );
      if (st.result.value === "complete") break;
      await sleep(150);
    }
    // 默认 6.5s：轻量视图首屏也要等 React 挂载 + 一次数据请求，
    // 4s 在冷启动的 Chrome 上会偶发「正文只有 147 字」的假红。
    await sleep(t.wait ?? 6500);

    const probe = await cdp.send(
      "Runtime.evaluate",
      {
        expression: `(() => {
          const txt = document.body.innerText || "";
          const note = ${JSON.stringify(t.snip ?? "")};
          const at = note ? txt.indexOf(note) : -1;
          return {
            len: txt.trim().length,
            crash: txt.includes("这块界面渲染失败了"),
            blank: (document.querySelector("#root")?.children.length ?? 0) === 0,
            missing: ${JSON.stringify(t.required)}.filter((s) => !txt.includes(s)),
            snip: at < 0 ? "" : txt.slice(at, at + 420).replace(/\\s+/g, " "),
            head: txt.replace(/\\s+/g, " ").slice(0, 120),
          };
        })()`,
        returnByValue: true,
      },
      sessionId,
    );
    const r = probe.result.value ?? {};
    const problems = [];
    if (r.crash) problems.push("错误边界被触发");
    if (r.blank) problems.push("#root 无子节点（整页空白）");
    if ((r.len ?? 0) < 200) problems.push(`正文只有 ${r.len ?? 0} 字（疑似空白）`);
    if (r.missing?.length) problems.push("缺面板: " + r.missing.join(" / "));
    // 允许的已知源故障：逐笔是东财单源，连续探测会临时 502。界面已经把错误
    // 原文显示出来了（required 面板仍齐全），这种 502 不是崩溃。但仍要区分：
    // 只有「缺面板/空白/崩溃」都没发生时才放行，且只放行声明过的目标。
    const benign = (t.allowedErrors ?? []);
    const realErrors = log.filter((line) =>
      !benign.some((pattern) => line.includes(pattern)));
    if (realErrors.length) problems.push(`${realErrors.length} 条控制台报错`);

    rows.push({ 视图: t.name, 字数: r.len ?? 0, 结果: problems.length ? "✗ " + problems.join("；") : "✓", errors: log, snip: r.snip ?? "" });
    if (problems.length) failures++;
  }

  cdp.ws.close();
} finally {
  cleanup();
}

if (AS_JSON) {
  console.log(JSON.stringify({ failures, rows }, null, 2));
} else {
  for (const r of rows) {
    console.log(`  ${r.结果 === "✓" ? "✓" : "✗"} ${r.视图.padEnd(12, " ")} ${String(r.字数).padStart(5)} 字  ${r.结果 === "✓" ? "" : r.结果.slice(2)}`);
    if (r.errors.length) for (const e of r.errors) console.log(`      · ${e}`);
    if (DUMP && r.snip) console.log(`      「${r.snip.slice(0, 400)}」`);
  }
  console.log(failures ? `\n界面巡检失败：${failures}/${rows.length}` : `\n界面巡检通过：${rows.length}/${rows.length} 视图无崩溃、无空白、无控制台报错`);
}

process.exit(failures ? 1 : 0);
