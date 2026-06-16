"use client";

import Image from "next/image";
import { useRef } from "react";
import { DB_TYPE_LOGOS } from "@/lib/logos";
import { cn } from "@/lib/utils/cn";
import type { DBType, DBTypeKind } from "@/types/datasource";

/** Step 1 of the drawer: the family first (a database or an API), then which
 * one. Two questions instead of one grid of four cards, because they are not
 * the same question — the family decides what the rest of the form even asks
 * for, and it is the one thing an existing datasource can never change. */

const KIND_CARDS: { kind: DBTypeKind; label: string; detail: string; icon: React.ReactNode }[] = [
  {
    kind: "sql",
    label: "SQL database",
    detail: "A host, a port and a read-only user. Tables are read straight from the database.",
    icon: (
      <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth={1.7}>
        <ellipse cx="12" cy="5.5" rx="7.5" ry="3" />
        <path d="M4.5 5.5v13c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3v-13" />
        <path d="M4.5 12c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3" />
      </svg>
    ),
  },
  {
    kind: "api",
    label: "API",
    detail: "A base URL and its authentication. You declare the endpoints, they become tables.",
    icon: (
      <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth={1.7}>
        <path d="M3 8h13l-3-3M21 16H8l3 3" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    ),
  },
];

/** One line per connector, so the second question isn't a bare brand name.
 * Unknown codes simply get none — a connector added later shouldn't need this
 * file edited to render. */
const TYPE_DETAIL: Record<string, string> = {
  postgresql: "Host, port, database, schema.",
  mssql: "Host, port, database, schema.",
  rest_api: "Any JSON API. Endpoints are declared, or imported from an OpenAPI spec.",
  odata: "Entity sets and their keys are discovered from $metadata.",
};

function CardGroup({
  label,
  columns,
  children,
}: {
  label: string;
  /** The family cards are the headline choice and sit side by side; the
   * connectors stack, because at the drawer's default width two columns turn
   * their one-line hint into four. */
  columns: 1 | 2;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);

  // Arrow keys move between the cards of one group, the way a radio group is
  // expected to behave — the cards are buttons, so the browser gives us
  // nothing for free here.
  const onKeyDown = (e: React.KeyboardEvent) => {
    const keys = ["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp", "Home", "End"];
    if (!keys.includes(e.key)) return;
    const cards = Array.from(
      ref.current?.querySelectorAll<HTMLButtonElement>('[role="radio"]:not([disabled])') ?? []
    );
    if (cards.length === 0) return;
    e.preventDefault();
    const at = cards.indexOf(document.activeElement as HTMLButtonElement);
    const next =
      e.key === "Home"
        ? 0
        : e.key === "End"
          ? cards.length - 1
          : e.key === "ArrowRight" || e.key === "ArrowDown"
            ? (at + 1 + cards.length) % cards.length
            : (at - 1 + cards.length) % cards.length;
    cards[next].focus();
  };

  return (
    <div className="space-y-1.5">
      <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</span>
      <div
        ref={ref}
        role="radiogroup"
        aria-label={label}
        onKeyDown={onKeyDown}
        className={cn("grid gap-2", columns === 2 ? "grid-cols-2" : "grid-cols-1")}
      >
        {children}
      </div>
    </div>
  );
}

function Card({
  selected,
  tabStop,
  disabled,
  onSelect,
  label,
  detail,
  icon,
  layout = "stacked",
}: {
  selected: boolean;
  /** Roving tab stop: exactly one card per group is reachable by Tab. */
  tabStop: boolean;
  disabled?: boolean;
  onSelect: () => void;
  label: string;
  detail?: string;
  icon?: React.ReactNode;
  /** `stacked`: icon and title on one line, the hint under them (the tall
   * family cards). `row`: icon on the left of both (the connector list). */
  layout?: "stacked" | "row";
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      // One Tab lands on the group, arrows move inside it.
      tabIndex={tabStop ? 0 : -1}
      disabled={disabled}
      onClick={onSelect}
      className={cn(
        "rounded-lg border p-3 text-left transition-colors",
        "focus:outline-none focus-visible:ring-2 focus-visible:ring-primary",
        "disabled:cursor-not-allowed disabled:opacity-40",
        selected
          ? "border-primary bg-primary/5 ring-1 ring-primary/30"
          : "border-border hover:border-primary/50 hover:bg-muted/40",
        layout === "stacked" ? "flex flex-col gap-1.5" : "flex items-start gap-2.5"
      )}
    >
      {icon && (
        <span className={cn("shrink-0", selected ? "text-primary" : "text-muted-foreground")} aria-hidden>
          {icon}
        </span>
      )}
      <span className={cn("min-w-0", layout === "stacked" && "contents")}>
        <span className="block text-sm font-medium text-foreground">{label}</span>
        {detail && <span className="block text-xs leading-snug text-muted-foreground">{detail}</span>}
      </span>
    </button>
  );
}

export function SourcePicker({
  dbTypes,
  kind,
  dbTypeId,
  onKindChange,
  onTypeChange,
  lockedKind,
}: {
  dbTypes: DBType[];
  kind: DBTypeKind | null;
  dbTypeId: number | null;
  onKindChange: (kind: DBTypeKind) => void;
  onTypeChange: (dbType: DBType) => void;
  /** On an existing datasource: the family it already belongs to. Switching
   * between a database and an API is refused by the backend, so the other
   * card is disabled rather than silently failing on save. */
  lockedKind?: DBTypeKind;
}) {
  const kinds = KIND_CARDS.filter((card) => dbTypes.some((t) => t.kind === card.kind));
  const typesOfKind = kind ? dbTypes.filter((t) => t.kind === kind) : [];
  // Nothing chosen yet: the first selectable card carries the group's tab stop.
  const firstKind = kinds.find((card) => !lockedKind || lockedKind === card.kind)?.kind;

  return (
    <div className="space-y-4">
      <CardGroup label="What are you connecting?" columns={2}>
        {kinds.map((card) => (
          <Card
            key={card.kind}
            selected={kind === card.kind}
            tabStop={kind ? kind === card.kind : firstKind === card.kind}
            disabled={!!lockedKind && lockedKind !== card.kind}
            onSelect={() => onKindChange(card.kind)}
            label={card.label}
            detail={card.detail}
            icon={card.icon}
          />
        ))}
      </CardGroup>

      {typesOfKind.length > 0 && (
        <CardGroup label={kind === "api" ? "Which API?" : "Which database?"} columns={1}>
          {typesOfKind.map((dbType, index) => (
            <Card
              key={dbType.id}
              selected={dbTypeId === dbType.id}
              tabStop={
                typesOfKind.some((t) => t.id === dbTypeId) ? dbTypeId === dbType.id : index === 0
              }
              onSelect={() => onTypeChange(dbType)}
              layout="row"
              label={dbType.name}
              detail={TYPE_DETAIL[dbType.code]}
              icon={
                DB_TYPE_LOGOS[dbType.code] ? (
                  <Image
                    src={DB_TYPE_LOGOS[dbType.code]}
                    alt=""
                    width={24}
                    height={24}
                    className="h-6 w-6 object-contain"
                  />
                ) : (
                  KIND_CARDS.find((c) => c.kind === dbType.kind)?.icon
                )
              }
            />
          ))}
        </CardGroup>
      )}
    </div>
  );
}
