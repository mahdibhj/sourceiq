"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

const WIDTH_STORAGE_KEY = "drawer-width";
const DEFAULT_WIDTH = 448; // matches the old fixed max-w-md
const MIN_WIDTH = 320;

export function Drawer({
  open,
  onOpenChange,
  title,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: React.ReactNode;
}) {
  // Shared across every drawer in the app (column info, table info, etc.) —
  // one remembered width, not a per-screen setting, so dragging it once
  // anywhere sticks everywhere. Read in an effect, not the useState
  // initializer, since this component is a "use client" component that still
  // gets server-rendered on first paint — `localStorage` doesn't exist there.
  const [width, setWidth] = useState(DEFAULT_WIDTH);
  const widthRef = useRef(width);
  widthRef.current = width;

  useEffect(() => {
    const saved = Number(localStorage.getItem(WIDTH_STORAGE_KEY));
    if (saved > 0) setWidth(saved);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onOpenChange(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  const handleResizeStart = (e: React.MouseEvent) => {
    e.preventDefault();
    const startCursor = document.body.style.cursor;
    const startUserSelect = document.body.style.userSelect;
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";

    const onMouseMove = (moveEvent: MouseEvent) => {
      const maxWidth = window.innerWidth * 0.9;
      const next = window.innerWidth - moveEvent.clientX;
      setWidth(Math.min(Math.max(next, MIN_WIDTH), maxWidth));
    };
    const onMouseUp = () => {
      document.body.style.cursor = startCursor;
      document.body.style.userSelect = startUserSelect;
      localStorage.setItem(WIDTH_STORAGE_KEY, String(widthRef.current));
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
  };

  if (!open) return null;

  return createPortal(
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="absolute inset-0 bg-black/30" onClick={() => onOpenChange(false)} />
      <div
        className="relative flex h-full flex-col border-l border-border bg-background p-6 pl-7 shadow-lg"
        style={{ width, maxWidth: "95vw" }}
      >
        <div
          onMouseDown={handleResizeStart}
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize panel"
          className="absolute inset-y-0 left-0 w-1.5 cursor-col-resize touch-none select-none hover:bg-primary/30 active:bg-primary/40"
        />
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold text-foreground">{title}</h2>
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            className="rounded-md p-1 text-muted-foreground hover:bg-muted"
            aria-label="Close"
          >
            ✕
          </button>
        </div>
        <div className="modern-scrollbar flex-1 overflow-y-auto">{children}</div>
      </div>
    </div>,
    document.body
  );
}
