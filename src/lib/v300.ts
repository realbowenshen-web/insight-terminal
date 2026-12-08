import { API_BASE, ApiError } from "../api";

const _MEM = new Map<string, { ts: number; data: any }>();
const _INFLIGHT = new Map<string, Promise<{ data: any }>>();
const CLIENT_TTL_MS = 120_000; // 2 分钟内重复切 Tab 0ms 瞬切，不发网络请求

/** value300 原始接口透传：返回 `{ data: <站点原始JSON> }`。
 *  内置前端 L0 内存缓存 + 并发去重 + 后端 L1/L2 SWR 缓存，切页 0ms 秒开。 */
export async function v300Get<T = any>(
  path: string,
  params?: Record<string, string | number | undefined>,
  force = false,
): Promise<{ data: T }> {
  const p = Object.entries(params ?? {})
    .filter(([, v]) => v !== undefined && v !== "")
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`)
    .join("&");
  const cacheKey = `${path}?${p}`;
  if (!force) {
    const hit = _MEM.get(cacheKey);
    if (hit && Date.now() - hit.ts < CLIENT_TTL_MS) {
      return { data: hit.data as T };
    }
    const inflight = _INFLIGHT.get(cacheKey);
    if (inflight) return inflight as Promise<{ data: T }>;
  }

  const url = `${API_BASE}/api/v300/raw?path=${encodeURIComponent(path)}&p=${encodeURIComponent(p)}`;
  const reqPromise = (async () => {
    let last: unknown = null;
    for (let i = 0; i < 3; i++) {
      try {
        const resp = await fetch(url);
        const text = await resp.text();
        const body = text ? JSON.parse(text) : null;
        if (!resp.ok) throw new ApiError(resp.status, (body && body.detail) || `HTTP ${resp.status}`);
        _MEM.set(cacheKey, { ts: Date.now(), data: body });
        return { data: body as T };
      } catch (e) {
        last = e;
        if (e instanceof ApiError && e.status < 500) break;
        await new Promise((r) => setTimeout(r, 300 * (i + 1)));
      }
    }
    throw last instanceof Error ? last : new Error(String(last));
  })().finally(() => {
    _INFLIGHT.delete(cacheKey);
  });

  _INFLIGHT.set(cacheKey, reqPromise);
  return reqPromise;
}

/** 站点通用的 `{success, data}` / `{code:0, data}` 解包，返回内层 data（或 null）。 */
export function unwrap<T = any>(resp: { data: any }): T | null {
  const b = resp?.data;
  if (!b) return null;
  if (b.success === false) return null;
  return (b.data ?? b) as T;
}
