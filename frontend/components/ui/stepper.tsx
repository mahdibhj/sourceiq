import { cn } from "@/lib/utils/cn";

export function Stepper({ steps, current }: { steps: string[]; current: number }) {
  return (
    <ol className="flex items-center">
      {steps.map((label, index) => {
        const stepNumber = index + 1;
        const isActive = stepNumber === current;
        const isDone = stepNumber < current;
        return (
          <li key={label} className="flex items-center">
            <div className="flex items-center gap-2">
              <span
                className={cn(
                  "flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-medium",
                  isDone
                    ? "bg-primary text-primary-foreground"
                    : isActive
                      ? "border-2 border-primary text-primary"
                      : "border border-border text-muted-foreground"
                )}
              >
                {stepNumber}
              </span>
              <span className={cn("text-sm", isActive ? "font-medium text-foreground" : "text-muted-foreground")}>
                {label}
              </span>
            </div>
            {index < steps.length - 1 && <span className="mx-3 h-px w-8 bg-border" />}
          </li>
        );
      })}
    </ol>
  );
}
