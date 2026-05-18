"use client";

import { InputHTMLAttributes, forwardRef } from "react";
import { cn } from "@/lib/utils/cn";

// A custom-styled checkbox — the native `<input type="checkbox">`
// stays in the DOM (for accessibility/form semantics/keyboard support) but is
// visually hidden via `appearance-none`; the box and animated check mark are
// drawn on top, keyed off the input's own `:checked` state via Tailwind's
// `peer`/`peer-checked` — no JS state duplication, works identically
// server-rendered or hydrated.
export const Checkbox = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => (
    <span className="relative inline-flex h-5 w-5 shrink-0 items-center justify-center">
      <input
        ref={ref}
        type="checkbox"
        className={cn(
          "peer h-5 w-5 shrink-0 cursor-pointer appearance-none rounded-md border-2 border-border bg-background transition-colors checked:border-primary checked:bg-primary hover:border-primary/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:cursor-not-allowed disabled:opacity-50",
          className
        )}
        {...props}
      />
      <svg
        aria-hidden="true"
        viewBox="0 0 16 16"
        className="pointer-events-none absolute h-3 w-3 scale-50 text-primary-foreground opacity-0 transition-all duration-150 ease-out peer-checked:scale-100 peer-checked:opacity-100"
      >
        <path
          d="M3.5 8.5l3 3 6-6.5"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  )
);
Checkbox.displayName = "Checkbox";
