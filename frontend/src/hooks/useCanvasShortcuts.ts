/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Global canvas keyboard shortcuts (Ctrl+Z, Ctrl+Shift+Z, Ctrl+Y, Ctrl+0, Delete, V, H, Esc). */

import { useEffect } from "react";

interface UseCanvasShortcutsOptions {
  hasSelection: boolean;
  onUndo: () => void;
  onRedo: () => void;
  onFitView: () => void;
  onDeleteSelection: () => void;
  onSetInteractionMode: (mode: "select" | "pan") => void;
  onEscape: () => void;
}

function isEditableElement(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  return (
    el.tagName === "INPUT" ||
    el.tagName === "TEXTAREA" ||
    el.tagName === "SELECT" ||
    el.isContentEditable
  );
}

export function useCanvasShortcuts({
  hasSelection,
  onUndo,
  onRedo,
  onFitView,
  onDeleteSelection,
  onSetInteractionMode,
  onEscape,
}: UseCanvasShortcutsOptions): void {
  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      // Do not intercept shortcuts when a modal dialog or 3D viewer is open.
      if (document.querySelector(".modal-backdrop")) {
        return;
      }
      if (isEditableElement(ev.target)) {
        return;
      }

      if (ev.key === "Escape") {
        onEscape();
        return;
      }

      const mod = ev.ctrlKey || ev.metaKey;
      const lower = ev.key.toLowerCase();

      if (mod && lower === "z") {
        ev.preventDefault();
        if (ev.shiftKey) {
          onRedo();
        } else {
          onUndo();
        }
        return;
      }
      if (mod && lower === "y") {
        ev.preventDefault();
        onRedo();
        return;
      }
      if (mod && ev.key === "0") {
        ev.preventDefault();
        onFitView();
        return;
      }
      if (!mod && !ev.altKey && !ev.shiftKey && lower === "v") {
        ev.preventDefault();
        onSetInteractionMode("select");
        return;
      }
      if (!mod && !ev.altKey && !ev.shiftKey && lower === "h") {
        ev.preventDefault();
        onSetInteractionMode("pan");
        return;
      }
      if ((ev.key === "Delete" || ev.key === "Backspace") && hasSelection) {
        ev.preventDefault();
        onDeleteSelection();
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    hasSelection,
    onDeleteSelection,
    onEscape,
    onFitView,
    onRedo,
    onSetInteractionMode,
    onUndo,
  ]);
}
