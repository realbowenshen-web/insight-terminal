import { useEffect } from "react";

export interface ContextMenuState {
  x: number;
  y: number;
  key: string;
  code: string;
  name: string;
  kind: "stock" | "fund";
}

/** 桌面端右键快捷菜单（对齐并超越 App 长按菜单：加自选 / 看详情 / 一键回测 / 复制代码）。 */
export function ContextMenu({
  menu,
  onClose,
  onAddWatch,
  onOpenDetail,
  onBacktest,
  onCopy,
}: {
  menu: ContextMenuState | null;
  onClose: () => void;
  onAddWatch: (key: string, name: string) => void;
  onOpenDetail: (menu: ContextMenuState) => void;
  onBacktest?: (code: string) => void;
  onCopy: (code: string) => void;
}) {
  useEffect(() => {
    if (!menu) return;
    const hide = () => onClose();
    window.addEventListener("click", hide);
    window.addEventListener("scroll", hide, true);
    return () => {
      window.removeEventListener("click", hide);
      window.removeEventListener("scroll", hide, true);
    };
  }, [menu, onClose]);

  if (!menu) return null;

  return (
    <div
      style={{
        position: "fixed",
        top: Math.min(menu.y, window.innerHeight - 170),
        left: Math.min(menu.x, window.innerWidth - 190),
        zIndex: 90,
        width: 180,
        background: "var(--panel)",
        border: "1px solid var(--border-2)",
        borderRadius: 9,
        padding: 4,
        boxShadow: "0 14px 36px #000000aa",
      }}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="tiny muted" style={{ padding: "4px 8px", borderBottom: "1px solid var(--border)" }}>
        {menu.name} ({menu.code})
      </div>
      <button className="search-hit" style={{ gridTemplateColumns: "1fr", padding: "6px 8px" }}
        onClick={() => { onAddWatch(menu.key, menu.name); onClose(); }}>
        + 加入自选池
      </button>
      <button className="search-hit" style={{ gridTemplateColumns: "1fr", padding: "6px 8px" }}
        onClick={() => { onOpenDetail(menu); onClose(); }}>
        打开完整详情页
      </button>
      {onBacktest ? (
        <button className="search-hit" style={{ gridTemplateColumns: "1fr", padding: "6px 8px" }}
          onClick={() => { onBacktest(menu.code); onClose(); }}>
          一键策略回测
        </button>
      ) : null}
      <button className="search-hit" style={{ gridTemplateColumns: "1fr", padding: "6px 8px" }}
        onClick={() => { onCopy(menu.code); onClose(); }}>
        复制代码 ({menu.code})
      </button>
    </div>
  );
}
