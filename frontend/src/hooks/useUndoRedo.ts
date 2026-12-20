/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Graph undo/redo history stack with rapid parameter-edit coalescing and gesture snapshots. */

import { useCallback, useRef, useState } from "react";
import { cloneGraph } from "../utils/graph";
import type { WorkflowGraph } from "../types";

const MAX_HISTORY_DEPTH = 50;
const COALESCE_WINDOW_MS = 650;

export function useUndoRedo(
  graph: WorkflowGraph,
  onGraphChange: (next: WorkflowGraph) => void,
) {
  const graphRef = useRef<WorkflowGraph>(graph);
  graphRef.current = graph;

  const undoStackRef = useRef<WorkflowGraph[]>([]);
  const redoStackRef = useRef<WorkflowGraph[]>([]);
  const lastCoalesceRef = useRef<{ key: string; at: number } | null>(null);
  const preDragGraphRef = useRef<WorkflowGraph | null>(null);
  const preResizeGraphRef = useRef<WorkflowGraph | null>(null);
  const resizingGroupIdsRef = useRef<Set<string>>(new Set());
  const [, setHistoryVersion] = useState(0);

  const pushUndoSnapshot = useCallback((snapshot: WorkflowGraph) => {
    undoStackRef.current.push(snapshot);
    if (undoStackRef.current.length > MAX_HISTORY_DEPTH) {
      undoStackRef.current.shift();
    }
    redoStackRef.current = [];
    lastCoalesceRef.current = null;
    setHistoryVersion((v) => v + 1);
  }, []);

  const commitGraph = useCallback(
    (next: WorkflowGraph, recordHistory = true, coalesceKey?: string) => {
      if (recordHistory) {
        const now = Date.now();
        const prev = lastCoalesceRef.current;
        const canCoalesce =
          Boolean(coalesceKey) &&
          prev !== null &&
          prev.key === coalesceKey &&
          now - prev.at < COALESCE_WINDOW_MS &&
          undoStackRef.current.length > 0;

        if (canCoalesce) {
          lastCoalesceRef.current = { key: coalesceKey!, at: now };
        } else {
          undoStackRef.current.push(cloneGraph(graphRef.current));
          if (undoStackRef.current.length > MAX_HISTORY_DEPTH) {
            undoStackRef.current.shift();
          }
          redoStackRef.current = [];
          lastCoalesceRef.current = coalesceKey ? { key: coalesceKey, at: now } : null;
          setHistoryVersion((v) => v + 1);
        }
      }
      graphRef.current = next;
      onGraphChange(next);
    },
    [onGraphChange],
  );

  const handleUndo = useCallback(() => {
    const prev = undoStackRef.current.pop();
    if (!prev) return;
    redoStackRef.current.push(cloneGraph(graphRef.current));
    lastCoalesceRef.current = null;
    setHistoryVersion((v) => v + 1);
    graphRef.current = prev;
    onGraphChange(prev);
  }, [onGraphChange]);

  const handleRedo = useCallback(() => {
    const next = redoStackRef.current.pop();
    if (!next) return;
    undoStackRef.current.push(cloneGraph(graphRef.current));
    lastCoalesceRef.current = null;
    setHistoryVersion((v) => v + 1);
    graphRef.current = next;
    onGraphChange(next);
  }, [onGraphChange]);

  const beginDragSnapshot = useCallback(() => {
    preDragGraphRef.current = cloneGraph(graphRef.current);
  }, []);

  const endDragSnapshot = useCallback(() => {
    const pre = preDragGraphRef.current;
    preDragGraphRef.current = null;
    if (pre && JSON.stringify(pre) !== JSON.stringify(graphRef.current)) {
      pushUndoSnapshot(pre);
    }
  }, [pushUndoSnapshot]);

  const trackGroupResizeStart = useCallback((groupId: string) => {
    if (!resizingGroupIdsRef.current.has(groupId)) {
      if (resizingGroupIdsRef.current.size === 0) {
        preResizeGraphRef.current = cloneGraph(graphRef.current);
      }
      resizingGroupIdsRef.current.add(groupId);
    }
  }, []);

  const trackGroupResizeEnd = useCallback((groupId: string): WorkflowGraph | null => {
    if (!resizingGroupIdsRef.current.has(groupId)) {
      return null;
    }
    resizingGroupIdsRef.current.delete(groupId);
    if (resizingGroupIdsRef.current.size === 0 && preResizeGraphRef.current) {
      const snap = preResizeGraphRef.current;
      preResizeGraphRef.current = null;
      return snap;
    }
    return null;
  }, []);

  return {
    graphRef,
    canUndo: undoStackRef.current.length > 0,
    canRedo: redoStackRef.current.length > 0,
    pushUndoSnapshot,
    commitGraph,
    handleUndo,
    handleRedo,
    beginDragSnapshot,
    endDragSnapshot,
    trackGroupResizeStart,
    trackGroupResizeEnd,
  };
}
