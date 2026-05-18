export type BarChartItem = { label: string; value: number };

/**
 * Horizontal bar list — the right form here for magnitude-per-category data
 * where categories can be numerous or long-named (domain names, LLM task
 * names, usernames): a column layout would force label rotation or
 * truncation a horizontal list avoids. Single hue throughout — one series,
 * so each bar takes the same slot (dataviz skill's nominal-categorical rule:
 * "each bar takes the same slot-1 hue, no legend box needed for one
 * series"). The value is always shown as a direct label next to its bar,
 * never gated behind hover, and bar height (16px) stays under the 24px mark
 * spec cap.
 */
export function BarChart({
  items,
  valueFormatter,
}: {
  items: BarChartItem[];
  valueFormatter?: (value: number) => string;
}) {
  const max = Math.max(1, ...items.map((item) => item.value));
  const format = valueFormatter ?? ((value: number) => value.toLocaleString());

  return (
    <div className="space-y-2">
      {items.map((item) => (
        <div key={item.label} className="flex items-center gap-3">
          <span className="w-40 shrink-0 truncate text-xs text-muted-foreground" title={item.label}>
            {item.label}
          </span>
          <div className="h-4 flex-1 overflow-hidden rounded-full bg-muted/30">
            <div className="h-4 rounded-full bg-primary" style={{ width: `${(item.value / max) * 100}%` }} />
          </div>
          <span className="w-16 shrink-0 text-right text-xs font-medium tabular-nums text-foreground">
            {format(item.value)}
          </span>
        </div>
      ))}
    </div>
  );
}
