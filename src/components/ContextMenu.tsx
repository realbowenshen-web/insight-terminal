import { useEffect } from "react";

export interface ContextMenuState {
  x: number;
  y: number;
  key: string;
  code: string;
  name: string;
  kind: "stock" | "fund";
}

export interface MenuItem {
  label: string;
  onClick: () => void;
}

type LegacyProps = {
  menu: ContextMenuState | null;
  onClose: () => void;
  onAddWatch: (key: string, name: string) => void;
  onOpenDetail: (menu: ContextMenuState) => void;
  onBacktest?: (code: string) => void;
  onCopy: (code: string) => void;
  x?: undefined;
  y?: undefined;
  items?: undefined;
};

type ItemsProps = {
  x: number;
  y: number;
  items: MenuItem[];
  onClose: () => void;
  menu?: undefined;
};

/** 桌面端右键快捷菜单（兼容结构化自选菜单与自定义 items 列表）。 */
export function ContextMenu(props: LegacyProps | ItemsProps) {
  const active = props.items ? true : Boolean(props.menu);
  const onClose = props.onClose;

  useEffect(() => {
    if (!active) return;
    const hide = () => onClose();
    window.addEventListener("click", hide);
    window.addEventListener("scroll", hide, true);
    return () => {
      window.removeEventListener("click", hide);
      window.removeEventListener("scroll", hide, true);
    };
  }, [active, onClose]);

  if (!active) return null;

  if (props.items) {
    return (
      <div
        style={{
          position: "fixed",
          top: Math.min(props.y, window.innerHeight - 190),
          left: Math.min(props.x, window.innerWidth - 210),
          zIndex: 90,
          minWidth: 190,
          background: "var(--panel)",
          border: "1px solid var(--border-2)",
          borderRadius: 9,
          padding: 4,
          boxShadow: "0 14px 36px #000000aa",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {props.items.map((it, i) => (
          <button
            key={i}
            className="search-hit"
            style={{ gridTemplateColumns: "1fr", padding: "7px 10px" }}
            onClick={() => { it.onClick(); onClose(); }}
          >
            {it.label}
          </button>
        ))}
      </div>
    );
  }

  const menu = props.menu!;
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
        onClick={() => { props.onAddWatch(menu.key, menu.name); onClose(); }}>
        + 加入自选池
      </button>
      <button className="search-hit" style={{ gridTemplateColumns: "1fr", padding: "6px 8px" }}
        onClick={() => { props.onOpenDetail(menu); onClose(); }}>
        打开完整详情页
      </button>
      {props.onBacktest ? (
        <button className="search-hit" style={{ gridTemplateColumns: "1fr", padding: "6px 8px" }}
          onClick={() => { props.onBacktest!(menu.code); onClose(); }}>
          一键策略回测
        </button>
      ) : null}
      <button className="search-hit" style={{ gridTemplateColumns: "1fr", padding: "6px 8px" }}
        onClick={() => { props.onCopy(menu.code); onClose(); }}>
        复制代码 ({menu.code})
      </button>
    </div>
  );
}
