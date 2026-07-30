"use client";

import { indentLess, indentMore, toggleComment as toggleCommentCommand } from "@codemirror/commands";
import { sql } from "@codemirror/lang-sql";
import { keymap } from "@codemirror/view";
import CodeMirror, { type ReactCodeMirrorRef } from "@uiw/react-codemirror";
import { Prec } from "@codemirror/state";
import { forwardRef, useImperativeHandle, useMemo, useRef } from "react";
import { codeMirrorDialectFor } from "@/lib/sql/dialects";
import { sqlStudioTheme } from "@/lib/sql/codemirror-theme";

export type StudioSqlEditorHandle = {
  /** Inserts text at the current cursor position (or replaces the current
   * selection) and refocuses the editor — used by the object tree's
   * double-click-to-insert. */
  insertAtCursor: (text: string) => void;
  /** Toggles `--` line comments on every line touched by the current
   * selection (or just the caret's line with no selection) — mirrors
   * CodeMirror's default Mod-/ behavior, exposed as a toolbar button too. */
  toggleComment: () => void;
  /** Indents/outdents every line touched by the current selection (or the
   * caret's line with no selection) by one unit. */
  indent: (direction: "more" | "less") => void;
};

export const StudioSqlEditor = forwardRef<
  StudioSqlEditorHandle,
  {
    value: string;
    onChange: (value: string) => void;
    dialectCode: string;
    onExecute?: () => void;
    readOnly?: boolean;
  }
>(function StudioSqlEditor({ value, onChange, dialectCode, onExecute, readOnly }, ref) {
  const cmRef = useRef<ReactCodeMirrorRef>(null);

  useImperativeHandle(ref, () => ({
    insertAtCursor: (text: string) => {
      const view = cmRef.current?.view;
      if (!view) return;
      const { from, to } = view.state.selection.main;
      view.dispatch({ changes: { from, to, insert: text }, selection: { anchor: from + text.length } });
      view.focus();
    },
    toggleComment: () => {
      const view = cmRef.current?.view;
      if (!view) return;
      toggleCommentCommand(view);
      view.focus();
    },
    indent: (direction: "more" | "less") => {
      const view = cmRef.current?.view;
      if (!view) return;
      (direction === "more" ? indentMore : indentLess)(view);
      view.focus();
    },
  }));

  const extensions = useMemo(
    () => [
      sql({ dialect: codeMirrorDialectFor(dialectCode), upperCaseKeywords: true }),
      Prec.highest(keymap.of([{ key: "Mod-/", run: toggleCommentCommand }])),
      ...(onExecute
        ? [
            Prec.highest(
              keymap.of([
                {
                  key: "Mod-Enter",
                  run: () => {
                    onExecute();
                    return true;
                  },
                },
              ])
            ),
          ]
        : []),
    ],
    [dialectCode, onExecute]
  );

  return (
    <CodeMirror
      ref={cmRef}
      value={value}
      onChange={onChange}
      extensions={extensions}
      theme={sqlStudioTheme}
      readOnly={readOnly}
      basicSetup={{ lineNumbers: true, foldGutter: false, highlightActiveLine: true }}
      className="modern-scrollbar h-full overflow-auto rounded-lg border border-border text-xs"
      style={{ height: "100%" }}
    />
  );
});
