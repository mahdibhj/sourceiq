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
  horizontalListSortingStrategy,
  sortableKeyboardCoordinates,
  useSortable,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useState } from "react";
import { cn } from "@/lib/utils/cn";

type Tab = { value: string; label: string; content: React.ReactNode };

/**
 * Drag-reorderable variant of `components/ui/tabs.tsx`, kept as a separate
 * component rather than an extra mode on `Tabs` — `Tabs` is used unmodified
 * by five other screens with no reordering need, so this avoids pulling
 * dnd-kit into their bundles and avoids branching its prop contract for one
 * new caller. Visually identical to `Tabs` (same border-b-2 underline
 * style). `order` is the caller's already-merged (stored + live) order of
 * `value`s; this component is presentation-only and never persists on its
 * own — `onReorder` fires the full new order on drag-end.
 */
export function SortableTabs({
  tabs,
  order,
  onReorder,
  defaultValue,
}: {
  tabs: Tab[];
  order: string[];
  onReorder: (newOrder: string[]) => void;
  defaultValue?: string;
}) {
  const orderedTabs = order
    .map((value) => tabs.find((tab) => tab.value === value))
    .filter((tab): tab is Tab => Boolean(tab));
  const [active, setActive] = useState(defaultValue ?? orderedTabs[0]?.value);
  const activeTab = orderedTabs.find((tab) => tab.value === active) ?? orderedTabs[0];

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates })
  );

  const handleDragEnd = (event: DragEndEvent) => {
    const { active: activeItem, over } = event;
    if (!over || activeItem.id === over.id) return;
    const oldIndex = order.indexOf(String(activeItem.id));
    const newIndex = order.indexOf(String(over.id));
    if (oldIndex === -1 || newIndex === -1) return;
    onReorder(arrayMove(order, oldIndex, newIndex));
  };

  return (
    <div>
      <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
        <SortableContext items={order} strategy={horizontalListSortingStrategy}>
          <div className="flex gap-1 border-b border-border">
            {orderedTabs.map((tab) => (
              <SortableTabButton key={tab.value} tab={tab} active={active === tab.value} onClick={() => setActive(tab.value)} />
            ))}
          </div>
        </SortableContext>
      </DndContext>
      <div className="pt-4">{activeTab?.content}</div>
    </div>
  );
}

function SortableTabButton({ tab, active, onClick }: { tab: Tab; active: boolean; onClick: () => void }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: tab.value });
  const style = { transform: CSS.Transform.toString(transform), transition };

  return (
    <button
      ref={setNodeRef}
      style={style}
      type="button"
      onClick={onClick}
      className={cn(
        "touch-none border-b-2 px-4 py-2 text-sm font-medium transition-colors",
        active ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground",
        isDragging && "opacity-50"
      )}
      {...attributes}
      {...listeners}
    >
      {tab.label}
    </button>
  );
}
