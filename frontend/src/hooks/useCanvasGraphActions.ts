/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Graph mutation callbacks, selection tracking, undo/redo pruning, and React Flow change handlers. */

import { useCallback, useRef, useState } from "react";
import type { Connection, Edge, EdgeChange, NodeChange, ReactFlowInstance } from "@xyflow/react";
import { nextUid } from "../bridge";
import { useUndoRedo } from "./useUndoRedo";
import {
  checkConnectionAllowed,
  defaultParamsForSpec,
  findContainingGroupId,
  normalizeNodesForEdges,
} from "../utils/graph";
import type { GraphEdge, GraphNode, NodeSpec, PushToastFn, WorkflowGraph } from "../types";

interface UseCanvasGraphActionsOptions {
  graph: WorkflowGraph;
  catalogByType: Record<string, NodeSpec>;
  selectedNodeId: string | null;
  rf: ReactFlowInstance;
  onSelectNode: (nodeId: string | null) => void;
  onGraphChange: (next: WorkflowGraph) => void;
  onToast: PushToastFn;
  onClearOverlays: () => void;
}

export function useCanvasGraphActions({
  graph,
  catalogByType,
  selectedNodeId,
  rf,
  onSelectNode,
  onGraphChange,
  onToast,
  onClearOverlays,
}: UseCanvasGraphActionsOptions) {
  const [selectedNodeIds, setSelectedNodeIds] = useState<string[]>([]);
  const [selectedGroupIds, setSelectedGroupIds] = useState<string[]>([]);
  const [selectedEdgeIds, setSelectedEdgeIds] = useState<string[]>([]);

  // Preserve React Flow v12 measured dimensions across controlled rfNodes rebuilds so
  // adoptUserNodes never wipes internals.handleBounds (which unmounts edges and blocks drags).
  const measuredByIdRef = useRef<Record<string, { width: number; height: number }>>({});

  const selectedNodeIdRef = useRef<string | null>(selectedNodeId);
  selectedNodeIdRef.current = selectedNodeId;
  const selectedNodeIdsRef = useRef<string[]>(selectedNodeIds);
  selectedNodeIdsRef.current = selectedNodeIds;
  const selectedGroupIdsRef = useRef<string[]>(selectedGroupIds);
  selectedGroupIdsRef.current = selectedGroupIds;
  const selectedEdgeIdsRef = useRef<string[]>(selectedEdgeIds);
  selectedEdgeIdsRef.current = selectedEdgeIds;

  const {
    graphRef,
    canUndo,
    canRedo,
    pushUndoSnapshot,
    commitGraph,
    handleUndo: rawUndo,
    handleRedo: rawRedo,
    beginDragSnapshot,
    endDragSnapshot,
    trackGroupResizeStart,
    trackGroupResizeEnd,
  } = useUndoRedo(graph, onGraphChange);

  const pruneSelectionToGraph = useCallback(
    (g: WorkflowGraph) => {
      const nodeIds = new Set(g.nodes.map((n) => n.id));
      const groupIds = new Set((g.groups || []).map((grp) => grp.id));
      const edgeIds = new Set(g.edges.map((e) => e.id));
      for (const id of Object.keys(measuredByIdRef.current)) {
        if (!nodeIds.has(id) && !groupIds.has(id)) {
          delete measuredByIdRef.current[id];
        }
      }
      if (selectedNodeIdRef.current && !nodeIds.has(selectedNodeIdRef.current)) {
        onSelectNode(null);
      }
      setSelectedNodeIds((prev) => prev.filter((id) => nodeIds.has(id)));
      setSelectedGroupIds((prev) => prev.filter((id) => groupIds.has(id)));
      setSelectedEdgeIds((prev) => prev.filter((id) => edgeIds.has(id)));
    },
    [onSelectNode],
  );

  const handleUndo = useCallback(() => {
    rawUndo();
    pruneSelectionToGraph(graphRef.current);
  }, [graphRef, pruneSelectionToGraph, rawUndo]);

  const handleRedo = useCallback(() => {
    rawRedo();
    pruneSelectionToGraph(graphRef.current);
  }, [graphRef, pruneSelectionToGraph, rawRedo]);

  const clearSelection = useCallback(() => {
    onSelectNode(null);
    setSelectedNodeIds([]);
    setSelectedGroupIds([]);
    setSelectedEdgeIds([]);
  }, [onSelectNode]);

  const selectSingleNode = useCallback(
    (nodeId: string) => {
      setSelectedNodeIds([nodeId]);
      setSelectedGroupIds([]);
      setSelectedEdgeIds([]);
      onSelectNode(nodeId);
    },
    [onSelectNode],
  );

  const handleDeleteNode = useCallback(
    (nodeId: string) => {
      const cur = graphRef.current;
      const nextEdges = cur.edges.filter((e) => e.srcNode !== nodeId && e.dstNode !== nodeId);
      const nextNodes = normalizeNodesForEdges(
        cur.nodes.filter((n) => n.id !== nodeId),
        nextEdges,
      );
      setSelectedNodeIds((prev) => prev.filter((id) => id !== nodeId));
      if (selectedNodeIdRef.current === nodeId) {
        onSelectNode(null);
      }
      commitGraph({ ...cur, nodes: nextNodes, edges: nextEdges });
    },
    [commitGraph, graphRef, onSelectNode],
  );

  const handleDeleteGroup = useCallback(
    (groupId: string) => {
      const cur = graphRef.current;
      const next: WorkflowGraph = {
        ...cur,
        groups: (cur.groups || []).filter((g) => g.id !== groupId),
        nodes: cur.nodes.map((n) => (n.groupId === groupId ? { ...n, groupId: undefined } : n)),
      };
      setSelectedGroupIds((prev) => prev.filter((id) => id !== groupId));
      commitGraph(next);
    },
    [commitGraph, graphRef],
  );

  const handleDeleteEdge = useCallback(
    (edgeId: string) => {
      const cur = graphRef.current;
      const nextEdges = cur.edges.filter((e) => e.id !== edgeId);
      const nextNodes = normalizeNodesForEdges(cur.nodes, nextEdges);
      setSelectedEdgeIds((prev) => prev.filter((id) => id !== edgeId));
      commitGraph({ ...cur, nodes: nextNodes, edges: nextEdges });
    },
    [commitGraph, graphRef],
  );

  const handleDuplicateNode = useCallback(
    (nodeId: string) => {
      const cur = graphRef.current;
      const orig = cur.nodes.find((n) => n.id === nodeId);
      if (!orig) return;
      const newId = nextUid(`n_${orig.type}`);
      const clonePos = { x: Math.round(orig.pos.x + 48), y: Math.round(orig.pos.y + 48) };
      const groupId = findContainingGroupId(clonePos, cur.groups);
      const clone: GraphNode = {
        id: newId,
        type: orig.type,
        pos: clonePos,
        params: JSON.parse(JSON.stringify(orig.params || {})) as Record<string, unknown>,
        ...(groupId ? { groupId } : {}),
      };
      selectSingleNode(newId);
      commitGraph({ ...cur, nodes: [...cur.nodes, clone] });
    },
    [commitGraph, graphRef, selectSingleNode],
  );

  const handleDeleteSelection = useCallback(() => {
    const removedNodes = new Set<string>(selectedNodeIdsRef.current);
    if (selectedNodeIdRef.current) removedNodes.add(selectedNodeIdRef.current);
    const removedGroups = new Set<string>(selectedGroupIdsRef.current);
    const removedEdges = new Set<string>(selectedEdgeIdsRef.current);
    if (removedNodes.size === 0 && removedGroups.size === 0 && removedEdges.size === 0) {
      return;
    }
    const cur = graphRef.current;
    const nextEdges = cur.edges.filter(
      (e) =>
        !removedEdges.has(e.id) &&
        !removedNodes.has(e.srcNode) &&
        !removedNodes.has(e.dstNode),
    );
    const remainingNodes = cur.nodes
      .filter((n) => !removedNodes.has(n.id))
      .map((n) => (n.groupId && removedGroups.has(n.groupId) ? { ...n, groupId: undefined } : n));
    const next: WorkflowGraph = {
      ...cur,
      nodes: normalizeNodesForEdges(remainingNodes, nextEdges),
      groups: (cur.groups || []).filter((g) => !removedGroups.has(g.id)),
      edges: nextEdges,
    };
    setSelectedNodeIds([]);
    setSelectedGroupIds([]);
    setSelectedEdgeIds([]);
    if (selectedNodeIdRef.current && removedNodes.has(selectedNodeIdRef.current)) {
      onSelectNode(null);
    }
    commitGraph(next);
  }, [commitGraph, graphRef, onSelectNode]);

  const handleChangeParams = useCallback(
    (nodeId: string, patch: Record<string, unknown>, coalesceKey?: string) => {
      const cur = graphRef.current;
      const next: WorkflowGraph = {
        ...cur,
        nodes: cur.nodes.map((n) =>
          n.id === nodeId ? { ...n, params: { ...n.params, ...patch } } : n,
        ),
      };
      commitGraph(next, true, coalesceKey);
    },
    [commitGraph, graphRef],
  );

  const handleRenameGroup = useCallback(
    (groupId: string, nextLabel: string) => {
      const cur = graphRef.current;
      const next: WorkflowGraph = {
        ...cur,
        groups: (cur.groups || []).map((g) => (g.id === groupId ? { ...g, label: nextLabel } : g)),
      };
      commitGraph(next);
    },
    [commitGraph, graphRef],
  );

  const handleAddNodeAt = useCallback(
    (nodeType: string, flowPos?: { x: number; y: number }) => {
      const spec = catalogByType[nodeType];
      if (!spec) return;
      const cur = graphRef.current;
      let pos: { x: number; y: number };
      if (flowPos) {
        pos = { x: Math.round(flowPos.x - 128), y: Math.round(flowPos.y - 128) };
      } else {
        const offset = (cur.nodes.length % 5) * 32;
        const center = rf.screenToFlowPosition({
          x: window.innerWidth * 0.45 + offset,
          y: window.innerHeight * 0.45 + offset,
        });
        pos = { x: Math.round(center.x - 128), y: Math.round(center.y - 128) };
      }
      const newId = nextUid(`n_${nodeType}`);
      const groupId = findContainingGroupId(pos, cur.groups);
      const newNode: GraphNode = {
        id: newId,
        type: nodeType,
        pos,
        params: defaultParamsForSpec(spec),
        ...(groupId ? { groupId } : {}),
      };
      onClearOverlays();
      selectSingleNode(newId);
      commitGraph({ ...cur, nodes: [...cur.nodes, newNode] });
    },
    [catalogByType, commitGraph, graphRef, onClearOverlays, rf, selectSingleNode],
  );

  const handleAddGroupAt = useCallback(
    (flowX?: number, flowY?: number) => {
      const cur = graphRef.current;
      const pos =
        flowX !== undefined && flowY !== undefined
          ? { x: Math.round(flowX), y: Math.round(flowY) }
          : (() => {
              const c = rf.screenToFlowPosition({
                x: window.innerWidth * 0.35,
                y: window.innerHeight * 0.3,
              });
              return { x: Math.round(c.x), y: Math.round(c.y) };
            })();
      const newGroup = {
        id: nextUid("grp"),
        label: "新建阶段分组",
        pos,
        size: { w: 688, h: 440 },
      };
      commitGraph({ ...cur, groups: [...(cur.groups || []), newGroup] });
    },
    [commitGraph, graphRef, rf],
  );

  const handleQuickAddNext = useCallback(
    (srcNodeId: string, srcPortId: string, nextType: string, dstPortId: string) => {
      const cur = graphRef.current;
      const srcNode = cur.nodes.find((n) => n.id === srcNodeId);
      const spec = catalogByType[nextType];
      if (!srcNode || !spec) return;
      const newId = nextUid(`n_${nextType}`);
      const nextPos = { x: Math.round(srcNode.pos.x + 344), y: Math.round(srcNode.pos.y) };
      const groupId = findContainingGroupId(nextPos, cur.groups);
      const newNode: GraphNode = {
        id: newId,
        type: nextType,
        pos: nextPos,
        params: defaultParamsForSpec(spec),
        ...(groupId ? { groupId } : {}),
      };
      const newEdge: GraphEdge = {
        id: nextUid("e"),
        srcNode: srcNodeId,
        srcPort: srcPortId,
        dstNode: newId,
        dstPort: dstPortId,
      };
      const nextEdges = [...cur.edges, newEdge];
      const nextNodes = normalizeNodesForEdges([...cur.nodes, newNode], nextEdges);
      selectSingleNode(newId);
      commitGraph({ ...cur, nodes: nextNodes, edges: nextEdges });
    },
    [catalogByType, commitGraph, graphRef, selectSingleNode],
  );

  const handleConnect = useCallback(
    (conn: Connection) => {
      const cur = graphRef.current;
      const check = checkConnectionAllowed(cur, catalogByType, conn);
      if (!check.ok) {
        if (check.reason) onToast("warning", check.reason);
        return;
      }
      const dstNode = cur.nodes.find((n) => n.id === conn.target);
      const dstSpec = dstNode ? catalogByType[dstNode.type] : null;
      const dstPort = dstSpec?.inputs.find((p) => p.id === conn.targetHandle);
      let nextEdges = cur.edges;
      if (dstPort && !dstPort.multiple) {
        nextEdges = nextEdges.filter(
          (e) => !(e.dstNode === conn.target && e.dstPort === conn.targetHandle),
        );
      }
      const added: GraphEdge = {
        id: nextUid("e"),
        srcNode: conn.source!,
        srcPort: conn.sourceHandle!,
        dstNode: conn.target!,
        dstPort: conn.targetHandle!,
      };
      const updatedEdges = [...nextEdges, added];
      const normalizedNodes = normalizeNodesForEdges(cur.nodes, updatedEdges);
      commitGraph({ ...cur, nodes: normalizedNodes, edges: updatedEdges });
    },
    [catalogByType, commitGraph, graphRef, onToast],
  );

  const handleIsValidConnection = useCallback(
    (edgeOrConn: Edge | Connection) =>
      checkConnectionAllowed(graphRef.current, catalogByType, {
        source: edgeOrConn.source,
        target: edgeOrConn.target,
        sourceHandle: edgeOrConn.sourceHandle ?? null,
        targetHandle: edgeOrConn.targetHandle ?? null,
      }).ok,
    [catalogByType, graphRef],
  );

  const handleNodesChange = useCallback(
    (changes: NodeChange[]) => {
      const cur = graphRef.current;
      let nextNodes = cur.nodes;
      let nextGroups = cur.groups || [];
      let nextEdges = cur.edges;
      let mutated = false;
      let shouldRecord = false;
      let edgesRemoved = false;
      let pendingPostResizeSnapshot: WorkflowGraph | null = null;

      const nodeIdSet = new Set(cur.nodes.map((n) => n.id));
      const groupIdSet = new Set((cur.groups || []).map((g) => g.id));
      let selectChangedNodes = false;
      let selectChangedGroups = false;
      const nextSelNodes = new Set(selectedNodeIdsRef.current);
      if (selectedNodeIdRef.current && nodeIdSet.has(selectedNodeIdRef.current)) {
        nextSelNodes.add(selectedNodeIdRef.current);
      }
      const nextSelGroups = new Set(selectedGroupIdsRef.current);
      const finishedDragNodeIds = new Set<string>();
      let newlySelectedPrimary: string | null | undefined = undefined;

      for (const ch of changes) {
        if (ch.type === "select") {
          if (nodeIdSet.has(ch.id)) {
            selectChangedNodes = true;
            if (ch.selected) {
              nextSelNodes.add(ch.id);
              newlySelectedPrimary = ch.id;
            } else {
              nextSelNodes.delete(ch.id);
              if (selectedNodeIdRef.current === ch.id && newlySelectedPrimary === undefined) {
                newlySelectedPrimary = null;
              }
            }
          } else if (groupIdSet.has(ch.id)) {
            selectChangedGroups = true;
            if (ch.selected) nextSelGroups.add(ch.id);
            else nextSelGroups.delete(ch.id);
          }
        } else if (ch.type === "position") {
          if (ch.position) {
            const rx = Math.round(ch.position.x);
            const ry = Math.round(ch.position.y);
            if (nodeIdSet.has(ch.id)) {
              let changed = false;
              nextNodes = nextNodes.map((n) => {
                if (n.id === ch.id && (n.pos.x !== rx || n.pos.y !== ry)) {
                  changed = true;
                  return { ...n, pos: { x: rx, y: ry } };
                }
                return n;
              });
              if (changed) mutated = true;
            } else if (groupIdSet.has(ch.id)) {
              let changed = false;
              nextGroups = nextGroups.map((g) => {
                if (g.id === ch.id && (g.pos.x !== rx || g.pos.y !== ry)) {
                  changed = true;
                  return { ...g, pos: { x: rx, y: ry } };
                }
                return g;
              });
              if (changed) mutated = true;
            }
          }
          if (ch.dragging === false && nodeIdSet.has(ch.id)) {
            finishedDragNodeIds.add(ch.id);
          }
        } else if (ch.type === "dimensions") {
          if (ch.dimensions && ch.dimensions.width > 0 && ch.dimensions.height > 0) {
            measuredByIdRef.current[ch.id] = {
              width: ch.dimensions.width,
              height: ch.dimensions.height,
            };
          }
          if (groupIdSet.has(ch.id)) {
            if (ch.resizing === true) {
              trackGroupResizeStart(ch.id);
              if (ch.dimensions) {
                const w = Math.round(ch.dimensions.width);
                const h = Math.round(ch.dimensions.height);
                let changed = false;
                nextGroups = nextGroups.map((g) => {
                  if (g.id === ch.id && (g.size.w !== w || g.size.h !== h)) {
                    changed = true;
                    return { ...g, size: { w, h } };
                  }
                  return g;
                });
                if (changed) mutated = true;
              }
            } else if (ch.resizing === false) {
              if (ch.dimensions) {
                const w = Math.round(ch.dimensions.width);
                const h = Math.round(ch.dimensions.height);
                let changed = false;
                nextGroups = nextGroups.map((g) => {
                  if (g.id === ch.id && (g.size.w !== w || g.size.h !== h)) {
                    changed = true;
                    return { ...g, size: { w, h } };
                  }
                  return g;
                });
                if (changed) mutated = true;
              }
              const snap = trackGroupResizeEnd(ch.id);
              if (snap) pendingPostResizeSnapshot = snap;
            }
          }
        } else if (ch.type === "remove") {
          delete measuredByIdRef.current[ch.id];
          nextNodes = nextNodes.filter((n) => n.id !== ch.id);
          nextGroups = nextGroups.filter((g) => g.id !== ch.id);
          if (groupIdSet.has(ch.id)) {
            nextNodes = nextNodes.map((n) => (n.groupId === ch.id ? { ...n, groupId: undefined } : n));
          }
          const filteredEdges = nextEdges.filter((e) => e.srcNode !== ch.id && e.dstNode !== ch.id);
          if (filteredEdges.length !== nextEdges.length) {
            edgesRemoved = true;
            nextEdges = filteredEdges;
          }
          nextSelNodes.delete(ch.id);
          nextSelGroups.delete(ch.id);
          selectChangedNodes = true;
          selectChangedGroups = true;
          if (selectedNodeIdRef.current === ch.id) newlySelectedPrimary = null;
          mutated = true;
          shouldRecord = true;
        }
      }

      if (finishedDragNodeIds.size > 0) {
        let membershipChanged = false;
        nextNodes = nextNodes.map((n) => {
          if (!finishedDragNodeIds.has(n.id)) return n;
          const nextGroupId = findContainingGroupId(n.pos, nextGroups);
          if ((n.groupId || undefined) === nextGroupId) return n;
          membershipChanged = true;
          return { ...n, groupId: nextGroupId };
        });
        if (membershipChanged) mutated = true;
      }

      if (selectChangedNodes) {
        const arr = Array.from(nextSelNodes);
        setSelectedNodeIds(arr);
        if (newlySelectedPrimary !== undefined) {
          onSelectNode(newlySelectedPrimary ?? (arr.length > 0 ? arr[arr.length - 1] : null));
        }
      }
      if (selectChangedGroups) {
        setSelectedGroupIds(Array.from(nextSelGroups));
      }

      if (mutated) {
        const finalNodes = edgesRemoved ? normalizeNodesForEdges(nextNodes, nextEdges) : nextNodes;
        commitGraph(
          { ...cur, nodes: finalNodes, groups: nextGroups, edges: nextEdges },
          shouldRecord,
        );
      }

      if (
        pendingPostResizeSnapshot &&
        JSON.stringify(pendingPostResizeSnapshot) !== JSON.stringify(graphRef.current)
      ) {
        pushUndoSnapshot(pendingPostResizeSnapshot);
      }
    },
    [
      commitGraph,
      graphRef,
      onSelectNode,
      pushUndoSnapshot,
      trackGroupResizeEnd,
      trackGroupResizeStart,
    ],
  );

  const handleEdgesChange = useCallback(
    (changes: EdgeChange[]) => {
      const removedIds = new Set<string>();
      let selectChanged = false;
      const nextSelEdges = new Set(selectedEdgeIdsRef.current);

      for (const ch of changes) {
        if (ch.type === "select") {
          selectChanged = true;
          if (ch.selected) nextSelEdges.add(ch.id);
          else nextSelEdges.delete(ch.id);
        } else if (ch.type === "remove") {
          removedIds.add(ch.id);
          nextSelEdges.delete(ch.id);
          selectChanged = true;
        }
      }

      if (selectChanged) {
        setSelectedEdgeIds(Array.from(nextSelEdges));
      }
      if (removedIds.size > 0) {
        const cur = graphRef.current;
        const nextEdges = cur.edges.filter((e) => !removedIds.has(e.id));
        const nextNodes = normalizeNodesForEdges(cur.nodes, nextEdges);
        commitGraph({ ...cur, nodes: nextNodes, edges: nextEdges });
      }
    },
    [commitGraph, graphRef],
  );

  const hasSelection = Boolean(
    selectedNodeId ||
      selectedNodeIds.length > 0 ||
      selectedGroupIds.length > 0 ||
      selectedEdgeIds.length > 0,
  );

  return {
    graphRef,
    measuredByIdRef,
    canUndo,
    canRedo,
    selectedNodeIds,
    selectedGroupIds,
    selectedEdgeIds,
    hasSelection,
    clearSelection,
    selectSingleNode,
    beginDragSnapshot,
    endDragSnapshot,
    handleUndo,
    handleRedo,
    handleDeleteNode,
    handleDeleteGroup,
    handleDeleteEdge,
    handleDuplicateNode,
    handleDeleteSelection,
    handleChangeParams,
    handleRenameGroup,
    handleAddNodeAt,
    handleAddGroupAt,
    handleQuickAddNext,
    handleConnect,
    handleIsValidConnection,
    handleNodesChange,
    handleEdgesChange,
  };
}
