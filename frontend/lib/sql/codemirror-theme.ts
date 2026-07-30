import { tags as t } from "@lezer/highlight";
import { createTheme } from "@uiw/codemirror-themes";

/** CSS-variable-driven theme — colors reference the app's own tokens
 * (globals.css) so the editor auto-adapts to light/dark the same way every
 * other themed surface in this app does, with no JS re-render needed. */
export const sqlStudioTheme = createTheme({
  theme: "light",
  settings: {
    background: "var(--background)",
    foreground: "var(--foreground)",
    caret: "var(--primary)",
    selection: "color-mix(in srgb, var(--primary) 20%, transparent)",
    selectionMatch: "color-mix(in srgb, var(--primary) 15%, transparent)",
    lineHighlight: "var(--muted)",
    gutterBackground: "var(--background)",
    gutterForeground: "var(--muted-foreground)",
    gutterActiveForeground: "var(--foreground)",
    gutterBorder: "var(--border)",
    fontFamily: "var(--font-mono), ui-monospace, monospace",
  },
  styles: [
    { tag: t.keyword, color: "var(--sql-keyword)", fontWeight: "600" },
    { tag: [t.string, t.special(t.string)], color: "var(--sql-string)" },
    { tag: t.number, color: "var(--sql-number)" },
    { tag: [t.comment, t.lineComment, t.blockComment], color: "var(--sql-comment)", fontStyle: "italic" },
    { tag: [t.function(t.variableName), t.typeName], color: "var(--sql-function)" },
    { tag: t.operator, color: "var(--foreground)" },
    { tag: t.punctuation, color: "var(--muted-foreground)" },
  ],
});
