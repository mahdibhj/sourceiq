"use client";

import {
  DndContext,
  type DragEndEvent,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { cn } from "@/lib/utils/cn";

/**
 * Generic sortable-row wrapper for `<table>` bodies — used by `KpiTable` now,
 * intended for Master Data grids later. Owns only drag mechanics; the
 * `<table>`/`<thead>`/`<tbody>` markup and styling stay with the caller.
 * `items` is the caller's already-merged (stored + live) row order;
 * `onReorder` fires the full new order on drag-end.
 *
 * Wraps the *whole* `<table>` (passed as `children`), not just `<tbody>` —
 * `DndContext` renders a hidden accessibility `<div>` as a sibling of its
 * children, which is invalid HTML (and triggers a React hydration warning)
 * directly inside `<table>`. Sitting one level up, outside the table
 * element, avoids that while still giving `useSortable` calls inside the
 * table's rows the context they need (React context isn't bound by DOM
 * nesting).
 */
export function SortableRows({
  items,
  onReorder,
  children,
}: {
  items: string[];
  onReorder: (newOrder: string[]) => void;
  children: React.ReactNode;
}) {
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates })
  );

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIndex = items.indexOf(String(active.id));
    const newIndex = items.indexOf(String(over.id));
    if (oldIndex === -1 || newIndex === -1) return;
    onReorder(arrayMove(items, oldIndex, newIndex));
  };

  return (
    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
      <SortableContext items={items} strategy={verticalListSortingStrategy}>
        {children}
      </SortableContext>
    </DndContext>
  );
}

/**
 * `disabled` suspends dragging without unmounting the row — used while a
 * column sort is active (`table-sort.tsx`), where the rows on screen are in
 * the sort's order, not the saved one, so a drop would persist an order the
 * user never arranged. The grip stays in place (greyed) rather than
 * disappearing, so the column layout doesn't shift when a sort is applied.
 */
export function SortableRow({
  id,
  onClick,
  className,
  disabled,
  children,
}: {
  id: string;
  onClick?: () => void;
  className?: string;
  disabled?: boolean;
  children: React.ReactNode;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id, disabled });
  const style = { transform: CSS.Transform.toString(transform), transition };

  return (
    <tr
      ref={setNodeRef}
      style={style}
      onClick={onClick}
      className={cn(className, isDragging && "relative z-10 opacity-50")}
    >
      <td
        className={cn("w-8 px-2 py-2", disabled ? "text-muted-foreground/30" : "text-muted-foreground")}
        onClick={(e) => e.stopPropagation()}
        title={disabled ? "Clear the column sort to reorder rows by hand" : undefined}
        {...attributes}
        {...listeners}
      >
        <GripIcon disabled={disabled} />
      </td>
      {children}
    </tr>
  );
}

function GripIcon({ disabled }: { disabled?: boolean }) {
  return (
    <svg
      viewBox="0 0 16 16"
      width="14"
      height="14"
      fill="currentColor"
      className={disabled ? "cursor-not-allowed" : "cursor-grab active:cursor-grabbing"}
      aria-hidden="true"
    >
      <circle cx="5" cy="3" r="1.2" />
      <circle cx="11" cy="3" r="1.2" />
      <circle cx="5" cy="8" r="1.2" />
      <circle cx="11" cy="8" r="1.2" />
      <circle cx="5" cy="13" r="1.2" />
      <circle cx="11" cy="13" r="1.2" />
    </svg>
  );
}
