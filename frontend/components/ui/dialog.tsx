"use client";

import { useEffect } from "react";
import { createPortal } from "react-dom";
import { cn } from "@/lib/utils/cn";

type DialogSize = "sm" | "lg";

// "lg" is ~60% of viewport width for content-heavy dialogs (e.g. the Pending AI
// Descriptions review queue) — everything else keeps the original compact width.
const sizeClasses: Record<DialogSize, string> = {
  sm: "max-w-sm",
  lg: "max-w-[60vw]",
};

export function Dialog({
  open,
  onOpenChange,
  title,
  children,
  size = "sm",
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: React.ReactNode;
  size?: DialogSize;
}) {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onOpenChange(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  if (!open) return null;

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/30" onClick={() => onOpenChange(false)} />
      <div
        className={cn(
          "relative w-full rounded-lg border border-border bg-background p-6 shadow-lg",
          sizeClasses[size]
        )}
      >
        <h2 className="mb-4 text-lg font-semibold text-foreground">{title}</h2>
        {children}
      </div>
    </div>,
    document.body
  );
}
