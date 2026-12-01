"use client";

import { useCallback, useRef, useState } from "react";

export type TipRow = [string, string];
export type TipContent = { title: string; rows: TipRow[] };

// Tiny shared hover/focus tooltip. Returns handlers to spread on a target and the floating element.
export function useTooltip() {
  const [tip, setTip] = useState<{ x: number; y: number; c: TipContent } | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  const place = useCallback((x: number, y: number, c: TipContent) => {
    const w = ref.current?.offsetWidth ?? 180;
    const h = ref.current?.offsetHeight ?? 80;
    let px = x + 14;
    let py = y + 14;
    if (typeof window !== "undefined") {
      if (px + w > window.innerWidth - 8) px = x - w - 14;
      if (py + h > window.innerHeight - 8) py = y - h - 14;
    }
    setTip({ x: px, y: py, c });
  }, []);

  const bind = (c: TipContent) => ({
    onMouseEnter: (e: React.MouseEvent) => place(e.clientX, e.clientY, c),
    onMouseMove: (e: React.MouseEvent) => place(e.clientX, e.clientY, c),
    onMouseLeave: () => setTip(null),
    onFocus: (e: React.FocusEvent) => {
      const r = (e.currentTarget as Element).getBoundingClientRect();
      place(r.left + r.width / 2, r.top + r.height / 2, c);
    },
    onBlur: () => setTip(null),
  });

  const node = tip ? (
    <div ref={ref} className="tooltip" style={{ left: tip.x, top: tip.y }} role="tooltip">
      <div className="t">{tip.c.title}</div>
      {tip.c.rows.map(([k, v], i) => (
        <div key={i} className="r">
          <span>{k}</span>
          <b>{v}</b>
        </div>
      ))}
    </div>
  ) : null;

  return { bind, node };
}
