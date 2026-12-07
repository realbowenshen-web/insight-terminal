import { useRef, useState } from "react";

export interface TabDef {
  id: string;
  label: string;
  badge?: string | number | null;
  hint?: string;
}

/** 将持久化的顺序归一化：剔除已下线 id，补齐新增 id，避免索引漂移。 */
export function normalizeTabOrder(saved: string[] | null, defaults: string[]): string[] {
  if (!saved || !saved.length) return [...defaults];
  const valid = new Set(defaults);
  const out = saved.filter((id) => valid.has(id));
  for (const id of defaults) {
    if (!out.includes(id)) out.push(id);
  }
  return out;
}

export function loadTabOrder(storageKey: string, defaults: string[]): string[] {
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) return [...defaults];
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) return normalizeTabOrder(parsed, defaults);
  } catch {
    // ignore storage errors
  }
  return [...defaults];
}

export function saveTabOrder(storageKey: string, order: string[]): void {
  try {
    window.localStorage.setItem(storageKey, JSON.stringify(order));
  } catch {
    // ignore
  }
}

/** 域内平级标签栏（对齐洞见财富 App：按 id 路由，支持拖拽调整显示顺序并持久化）。 */
export function SubTabBar({
  tabs,
  activeId,
  onSelect,
  storageKey,
  rightSlot,
}: {
  tabs: TabDef[];
  activeId: string;
  onSelect: (id: string) => void;
  storageKey?: string;
  rightSlot?: React.ReactNode;
}) {
  const defaultIds = tabs.map((t) => t.id);
  const [order, setOrder] = useState<string[]>(() =>
    storageKey ? loadTabOrder(storageKey, defaultIds) : defaultIds
  );
  const dragId = useRef<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);

  const normalized = normalizeTabOrder(order, defaultIds);
  const byId = new Map(tabs.map((t) => [t.id, t]));
  const orderedTabs = normalized
    .map((id) => byId.get(id))
    .filter((t): t is TabDef => Boolean(t));

  const onDropOn = (targetId: string) => {
    const src = dragId.current;
    dragId.current = null;
    setOverId(null);
    if (!src || src === targetId) return;
    const next = [...normalized];
    const from = next.indexOf(src);
    const to = next.indexOf(targetId);
    if (from < 0 || to < 0) return;
    next.splice(from, 1);
    next.splice(to, 0, src);
    setOrder(next);
    if (storageKey) saveTabOrder(storageKey, next);
  };

  return (
    <div className="subtab-bar">
      <div className="subtab-list" role="tablist">
        {orderedTabs.map((t) => {
          const active = t.id === activeId;
          const isOver = overId === t.id;
          return (
            <button
              key={t.id}
              role="tab"
              aria-selected={active}
              draggable={Boolean(storageKey)}
              title={storageKey ? `${t.hint ?? t.label}（可拖拽排序）` : (t.hint ?? t.label)}
              className={`subtab-item${active ? " active" : ""}${isOver ? " drag-over" : ""}`}
              onClick={() => onSelect(t.id)}
              onDragStart={() => { dragId.current = t.id; }}
              onDragOver={(e) => { if (storageKey) { e.preventDefault(); setOverId(t.id); } }}
              onDragLeave={() => { if (overId === t.id) setOverId(null); }}
              onDrop={(e) => { e.preventDefault(); onDropOn(t.id); }}
              onDragEnd={() => { dragId.current = null; setOverId(null); }}
            >
              <span>{t.label}</span>
              {t.badge !== null && t.badge !== undefined && t.badge !== "" ? (
                <span className="subtab-badge">{t.badge}</span>
              ) : null}
            </button>
          );
        })}
      </div>
      {rightSlot ? <div className="subtab-right">{rightSlot}</div> : null}
    </div>
  );
}
