/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Infinite node-graph workflow editor composing React Flow, custom chrome, and Inspector. */

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Background,
  BackgroundVariant,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import { useCanvasGraphActions } from "../hooks/useCanvasGraphActions";
import { useCanvasShortcuts } from "../hooks/useCanvasShortcuts";
import { canViewInThree } from "../utils/assets";
import {
  indexCatalogByType,
  resolveNodeAsset,
  resolveOutputPortType,
  resolveUpstreamAsset,
} from "../utils/graph";
import { CanvasNodeCard } from "./CanvasNodeCard";
import { GroupSectionNode } from "./GroupSectionNode";
import { InspectorPanel } from "./InspectorPanel";
import { CanvasContextMenu, type CanvasContextMenuState } from "./canvas/CanvasContextMenu";
import { CanvasEdge } from "./canvas/CanvasEdge";
import { CheckpointBar } from "./canvas/CheckpointBar";
import { EmptyCanvasGuide } from "./canvas/EmptyCanvasGuide";
import { LeftToolRail } from "./canvas/LeftToolRail";
import { NodeAddPalette } from "./canvas/NodeAddPalette";
import { ViewportBar } from "./canvas/ViewportBar";
import type {
  AssetRecord,
  CatalogData,
  NodeCategory,
  NodeRunRecord,
  RunRecord,
  ValidationReport,
  WorkflowGraph,
} from "../types";

const NODE_TYPES = {
  canvasNode: CanvasNodeCard,
  groupSection: GroupSectionNode,
};

const EDGE_TYPES = {
  canvasEdge: CanvasEdge,
};

const DEFAULT_EDGE_OPTIONS = {
  type: "canvasEdge",
};

const BUSY_STATUSES = new Set(["queued", "running", "checking", "downloading", "retargeting"]);

const MINIMAP_CATEGORY_COLORS: Record<NodeCategory, string> = {
  input: "#525660",
  image: "#2563eb",
  model3d: "#6d4aff",
  process: "#0d9488",
  output: "#16a34a",
};

interface CanvasEditorProps {
  graph: WorkflowGraph;
  catalog: CatalogData;
  nodeStates: Record<string, NodeRunRecord>;
  assets: Record<string, AssetRecord>;
  validation: ValidationReport | null;
  latestRun: RunRecord | null;
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string | null) => void;
  onGraphChange: (next: WorkflowGraph) => void;
  onRunNodes: (nodeIds?: string[]) => void;
  onContinueRun: (runId: string) => void;
  onStopRun: (runId: string) => void;
  onSelectCandidate: (nodeId: string, candidateId: string) => void;
  onOpenViewer: (asset: AssetRecord) => void;
  onImportToBlender: (assetId: string, restoreTransform: boolean) => void;
  onBeginViewportPlace: (assetId: string, autoRestore: boolean) => void;
  onSaveToDisk: (assetId: string) => void;
  onPickLocalFile: (nodeId: string | null, mediaKind: "all" | "image" | "model") => void;
  onCaptureBlender: (nodeId: string | null, mode: "mesh" | "viewport") => void;
  onEditMultiview: (nodeId: string, view: string, prompt: string) => void;
  onConvertAndExport: (nodeId: string, assetId: string, params: Record<string, unknown>) => void;
  onToast: (kind: "info" | "success" | "warning" | "error", message: string) => void;
}

const CanvasEditorInner: React.FC<CanvasEditorProps> = ({
  graph,
  catalog,
  nodeStates,
  assets,
  validation,
  latestRun,
  selectedNodeId,
  onSelectNode,
  onGraphChange,
  onRunNodes,
  onContinueRun,
  onStopRun,
  onSelectCandidate,
  onOpenViewer,
  onImportToBlender,
  onBeginViewportPlace,
  onSaveToDisk,
  onPickLocalFile,
  onCaptureBlender,
  onEditMultiview,
  onConvertAndExport,
  onToast,
}) => {
  const rf = useReactFlow();
  const [hideEdges, setHideEdges] = useState(false);
  const [showAddMenu, setShowAddMenu] = useState(false);
  const [floatingPalette, setFloatingPalette] = useState<{
    left: number;
    top: number;
    flowX: number;
    flowY: number;
  } | null>(null);
  const [contextMenu, setContextMenu] = useState<CanvasContextMenuState | null>(null);
  const [interactionMode, setInteractionMode] = useState<"select" | "pan">("select");
  const [showMiniMap, setShowMiniMap] = useState(() =>
    typeof window !== "undefined" ? window.innerWidth >= 900 : true,
  );
  const [zoomPct, setZoomPct] = useState(100);

  const catalogByType = useMemo(() => indexCatalogByType(catalog.nodes), [catalog.nodes]);

  const closeAllOverlays = useCallback(() => {
    setShowAddMenu(false);
    setFloatingPalette(null);
    setContextMenu(null);
  }, []);

  const actions = useCanvasGraphActions({
    graph,
    catalogByType,
    selectedNodeId,
    rf,
    onSelectNode,
    onGraphChange,
    onToast,
    onClearOverlays: closeAllOverlays,
  });

  const projectBusy =
    latestRun?.status === "running" ||
    latestRun?.status === "stopping" ||
    latestRun?.status === "paused";

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setZoomPct(Math.round(rf.getZoom() * 100));
    }, 120);
    return () => window.clearTimeout(timer);
  }, [rf]);

  const handleFitView = useCallback(() => {
    void rf.fitView({ padding: 0.2, duration: 220 }).then(() => {
      setZoomPct(Math.round(rf.getZoom() * 100));
    });
  }, [rf]);

  const handleZoomToPct = useCallback(
    (pct: number) => {
      setZoomPct(pct);
      void rf.zoomTo(pct / 100, { duration: 180 });
    },
    [rf],
  );

  useCanvasShortcuts({
    hasSelection: actions.hasSelection,
    onUndo: actions.handleUndo,
    onRedo: actions.handleRedo,
    onFitView: handleFitView,
    onDeleteSelection: actions.handleDeleteSelection,
    onSetInteractionMode: setInteractionMode,
    onEscape: closeAllOverlays,
  });

  const handleRunSingle = useCallback((nid: string) => onRunNodes([nid]), [onRunNodes]);
  const handlePickForNode = useCallback(
    (nid: string, mk: "image" | "model") => onPickLocalFile(nid, mk),
    [onPickLocalFile],
  );
  const handleCaptureForNode = useCallback(
    (nid: string, mode: "mesh" | "viewport") => onCaptureBlender(nid, mode),
    [onCaptureBlender],
  );

  const rfNodes = useMemo<Node[]>(() => {
    const measuredMap = actions.measuredByIdRef.current;
    const groupNodes: Node[] = (graph.groups || []).map((grp) => {
      const measured = measuredMap[grp.id];
      return {
        id: grp.id,
        type: "groupSection",
        position: { x: grp.pos.x, y: grp.pos.y },
        width: grp.size.w,
        height: grp.size.h,
        ...(measured ? { measured } : {}),
        style: { width: grp.size.w, height: grp.size.h },
        // Keep group frames strictly below edges (0) and nodes (0..1000) even when
        // React Flow adds +1000 via elevateNodesOnSelect while the group is selected.
        zIndex: -1001,
        selected: actions.selectedGroupIds.includes(grp.id),
        data: {
          groupId: grp.id,
          label: grp.label,
          onRenameGroup: actions.handleRenameGroup,
          onDeleteGroup: actions.handleDeleteGroup,
        },
      };
    });

    const itemNodes: Node[] = graph.nodes.map((node) => {
      const spec = catalogByType[node.type] || catalog.nodes[0];
      const nodeRun = nodeStates[node.id];
      const asset = resolveNodeAsset(node, nodeStates, assets);
      const outType = resolveOutputPortType(spec, node.params || {});
      const compatibleNext = outType ? catalog.compatibleNext[outType] || [] : [];
      const nodeErrors = (validation?.errors || []).filter((e) => e.nodeId === node.id);
      const measured = measuredMap[node.id];

      return {
        id: node.id,
        type: "canvasNode",
        position: { x: node.pos.x, y: node.pos.y },
        width: 256,
        height: 256,
        ...(measured ? { measured } : {}),
        selected: node.id === selectedNodeId || actions.selectedNodeIds.includes(node.id),
        data: {
          nodeId: node.id,
          spec,
          params: node.params || {},
          nodeRun,
          asset,
          quote: validation?.nodeQuotes?.[node.id] ?? 0,
          isStale: Boolean(validation?.staleNodes?.[node.id]),
          isPausedHere: latestRun?.status === "paused" && latestRun.pausedNodeId === node.id,
          projectBusy,
          errors: nodeErrors,
          compatibleNext,
          onRunSingle: handleRunSingle,
          onSelectCandidate,
          onOpenViewer,
          onImportToBlender,
          onBeginViewportPlace,
          onSaveToDisk,
          onQuickAddNext: actions.handleQuickAddNext,
          onPickLocalFile: handlePickForNode,
          onCaptureBlender: handleCaptureForNode,
        },
      };
    });

    return [...groupNodes, ...itemNodes];
  }, [
    actions.handleDeleteGroup,
    actions.handleQuickAddNext,
    actions.handleRenameGroup,
    actions.measuredByIdRef,
    actions.selectedGroupIds,
    actions.selectedNodeIds,
    assets,
    catalog.compatibleNext,
    catalog.nodes,
    catalogByType,
    graph.groups,
    graph.nodes,
    handleCaptureForNode,
    handlePickForNode,
    handleRunSingle,
    latestRun?.pausedNodeId,
    latestRun?.status,
    nodeStates,
    onBeginViewportPlace,
    onImportToBlender,
    onOpenViewer,
    onSaveToDisk,
    onSelectCandidate,
    projectBusy,
    selectedNodeId,
    validation?.errors,
    validation?.nodeQuotes,
    validation?.staleNodes,
  ]);

  const rfEdges = useMemo<Edge[]>(() => {
    if (hideEdges) return [];
    return graph.edges.map((e) => {
      const srcStatus = nodeStates[e.srcNode]?.status;
      const dstStatus = nodeStates[e.dstNode]?.status;
      const isRunning = Boolean(
        (srcStatus && BUSY_STATUSES.has(srcStatus)) || (dstStatus && BUSY_STATUSES.has(dstStatus)),
      );
      const isStale = Boolean(validation?.staleNodes?.[e.dstNode]);
      return {
        id: e.id,
        type: "canvasEdge",
        source: e.srcNode,
        sourceHandle: e.srcPort,
        target: e.dstNode,
        targetHandle: e.dstPort,
        selected: actions.selectedEdgeIds.includes(e.id),
        animated: isRunning,
        data: { isRunning, isStale },
      };
    });
  }, [actions.selectedEdgeIds, graph.edges, hideEdges, nodeStates, validation?.staleNodes]);

  const selectedNode = useMemo(
    () => graph.nodes.find((n) => n.id === selectedNodeId) || null,
    [graph.nodes, selectedNodeId],
  );

  const selectedNodeAsset = useMemo(
    () => (selectedNode ? resolveNodeAsset(selectedNode, nodeStates, assets) : undefined),
    [assets, nodeStates, selectedNode],
  );

  const selectedUpstreamAsset = useMemo(
    () => resolveUpstreamAsset(selectedNode, graph, nodeStates, assets),
    [assets, graph, nodeStates, selectedNode],
  );

  const pausedNodeLabel = useMemo(() => {
    if (!latestRun?.pausedNodeId) return "";
    const n = graph.nodes.find((x) => x.id === latestRun.pausedNodeId);
    return n ? catalogByType[n.type]?.label || n.type : "当前节点";
  }, [catalogByType, graph.nodes, latestRun?.pausedNodeId]);

  const miniMapNodeColor = useCallback((rfNode: Node) => {
    if (rfNode.type === "groupSection") return "rgba(255, 255, 255, 0.08)";
    if (rfNode.selected) return "#f9cf00";
    const spec = (rfNode.data as { spec?: { category?: NodeCategory } } | undefined)?.spec;
    return spec?.category ? MINIMAP_CATEGORY_COLORS[spec.category] : "#525660";
  }, []);

  const inspectorOpen = Boolean(selectedNode && catalogByType[selectedNode.type]);

  return (
    <div className={`editor-stage mode-${interactionMode}`}>
      <div className="canvas-wrap" onClick={closeAllOverlays}>
        <ReactFlow
          nodes={rfNodes}
          edges={rfEdges}
          nodeTypes={NODE_TYPES}
          edgeTypes={EDGE_TYPES}
          defaultEdgeOptions={DEFAULT_EDGE_OPTIONS}
          onNodesChange={actions.handleNodesChange}
          onEdgesChange={actions.handleEdgesChange}
          onNodeDragStart={actions.beginDragSnapshot}
          onNodeDragStop={actions.endDragSnapshot}
          onConnect={actions.handleConnect}
          isValidConnection={actions.handleIsValidConnection}
          nodesDraggable={interactionMode === "select"}
          elementsSelectable={interactionMode === "select"}
          panOnDrag
          selectionKeyCode="Shift"
          onPaneClick={(ev) => {
            setContextMenu(null);
            if (ev.detail === 2) {
              ev.stopPropagation();
              const flowPt = rf.screenToFlowPosition({ x: ev.clientX, y: ev.clientY });
              setShowAddMenu(false);
              setFloatingPalette({
                left: ev.clientX + 8,
                top: ev.clientY + 8,
                flowX: flowPt.x,
                flowY: flowPt.y,
              });
              return;
            }
            actions.clearSelection();
            closeAllOverlays();
          }}
          onPaneContextMenu={(ev) => {
            ev.preventDefault();
            setShowAddMenu(false);
            setFloatingPalette(null);
            const flowPt = rf.screenToFlowPosition({ x: ev.clientX, y: ev.clientY });
            setContextMenu({
              kind: "pane",
              clientX: ev.clientX,
              clientY: ev.clientY,
              flowX: flowPt.x,
              flowY: flowPt.y,
            });
          }}
          onNodeContextMenu={(ev, rfNode) => {
            ev.preventDefault();
            if (rfNode.type !== "canvasNode") return;
            setShowAddMenu(false);
            setFloatingPalette(null);
            const gNode = actions.graphRef.current.nodes.find((n) => n.id === rfNode.id);
            const spec = gNode ? catalogByType[gNode.type] : undefined;
            const asset = gNode ? resolveNodeAsset(gNode, nodeStates, assets) : undefined;
            setContextMenu({
              kind: "node",
              clientX: ev.clientX,
              clientY: ev.clientY,
              nodeId: rfNode.id,
              nodeLabel: spec?.label || "节点",
              canPreview3D: canViewInThree(asset),
            });
          }}
          onEdgeContextMenu={(ev, rfEdge) => {
            ev.preventDefault();
            setShowAddMenu(false);
            setFloatingPalette(null);
            setContextMenu({
              kind: "edge",
              clientX: ev.clientX,
              clientY: ev.clientY,
              edgeId: rfEdge.id,
            });
          }}
          onMoveEnd={(_ev, vp) => setZoomPct(Math.round(vp.zoom * 100))}
          fitView
          fitViewOptions={{ padding: 0.22 }}
          minZoom={0.25}
          maxZoom={2.5}
          deleteKeyCode={null}
          proOptions={{ hideAttribution: true }}
        >
          <Background variant={BackgroundVariant.Dots} gap={22} size={1.25} color="#25262c" />
          {showMiniMap && graph.nodes.length > 0 && (
            <MiniMap
              className={`canvas-minimap ${inspectorOpen ? "inspector-open" : ""}`}
              style={{ width: 168, height: 108 }}
              bgColor="rgba(16, 17, 20, 0.92)"
              nodeColor={miniMapNodeColor}
              nodeStrokeColor="rgba(255, 255, 255, 0.28)"
              nodeStrokeWidth={2}
              nodeBorderRadius={4}
              maskColor="rgba(9, 9, 11, 0.48)"
              maskStrokeColor="rgba(249, 207, 0, 0.45)"
              maskStrokeWidth={1.5}
              pannable
              zoomable
            />
          )}
        </ReactFlow>

        {graph.nodes.length === 0 && (
          <EmptyCanvasGuide
            onOpenAddMenu={() => {
              setFloatingPalette(null);
              setShowAddMenu(true);
            }}
            onPickLocalFile={() => onPickLocalFile(null, "all")}
            onCaptureMesh={() => onCaptureBlender(null, "mesh")}
          />
        )}

        <LeftToolRail
          showAddMenu={showAddMenu}
          interactionMode={interactionMode}
          showMiniMap={showMiniMap}
          onToggleAddMenu={() => {
            setFloatingPalette(null);
            setContextMenu(null);
            setShowAddMenu((v) => !v);
          }}
          onSetInteractionMode={setInteractionMode}
          onPickLocalFile={() => onPickLocalFile(null, "all")}
          onCaptureMesh={() => onCaptureBlender(null, "mesh")}
          onCaptureViewport={() => onCaptureBlender(null, "viewport")}
          onAddGroup={() => actions.handleAddGroupAt()}
          onToggleMiniMap={() => setShowMiniMap((v) => !v)}
        />

        {showAddMenu && (
          <NodeAddPalette
            catalog={catalog}
            onAddNode={(t) => actions.handleAddNodeAt(t)}
            onClose={() => setShowAddMenu(false)}
          />
        )}

        {floatingPalette && (
          <NodeAddPalette
            catalog={catalog}
            floatingPos={{ left: floatingPalette.left, top: floatingPalette.top }}
            onAddNode={(t) =>
              actions.handleAddNodeAt(t, { x: floatingPalette.flowX, y: floatingPalette.flowY })
            }
            onClose={() => setFloatingPalette(null)}
          />
        )}

        <ViewportBar
          hideEdges={hideEdges}
          zoomPct={zoomPct}
          canUndo={actions.canUndo}
          canRedo={actions.canRedo}
          onToggleEdges={() => setHideEdges((v) => !v)}
          onFitView={handleFitView}
          onZoomToPct={handleZoomToPct}
          onUndo={actions.handleUndo}
          onRedo={actions.handleRedo}
        />

        {latestRun?.status === "paused" && (
          <CheckpointBar
            runId={latestRun.id}
            pausedNodeLabel={pausedNodeLabel}
            onContinue={onContinueRun}
            onStop={onStopRun}
          />
        )}

        {contextMenu && (
          <CanvasContextMenu
            menu={contextMenu}
            hideEdges={hideEdges}
            projectBusy={projectBusy}
            onClose={() => setContextMenu(null)}
            onOpenAddPaletteAt={(clientX, clientY, flowX, flowY) => {
              setShowAddMenu(false);
              setFloatingPalette({ left: clientX, top: clientY, flowX, flowY });
            }}
            onAddGroupAt={(fx, fy) => actions.handleAddGroupAt(fx, fy)}
            onPickLocalFile={() => onPickLocalFile(null, "all")}
            onCaptureMesh={() => onCaptureBlender(null, "mesh")}
            onCaptureViewport={() => onCaptureBlender(null, "viewport")}
            onToggleEdges={() => setHideEdges((v) => !v)}
            onFitView={handleFitView}
            onRunNode={handleRunSingle}
            onPreviewNode3D={(nid) => {
              const gNode = actions.graphRef.current.nodes.find((n) => n.id === nid);
              const asset = gNode ? resolveNodeAsset(gNode, nodeStates, assets) : undefined;
              if (asset && canViewInThree(asset)) onOpenViewer(asset);
            }}
            onInspectNode={actions.selectSingleNode}
            onDuplicateNode={actions.handleDuplicateNode}
            onDeleteNode={actions.handleDeleteNode}
            onDeleteEdge={actions.handleDeleteEdge}
          />
        )}
      </div>

      {selectedNode && catalogByType[selectedNode.type] && (
        <InspectorPanel
          key={selectedNode.id}
          node={selectedNode}
          spec={catalogByType[selectedNode.type]}
          edges={graph.edges}
          nodeRun={nodeStates[selectedNode.id]}
          asset={selectedNodeAsset}
          upstreamAsset={selectedUpstreamAsset}
          quote={validation?.nodeQuotes?.[selectedNode.id] ?? 0}
          projectBusy={projectBusy}
          errors={(validation?.errors || []).filter((e) => e.nodeId === selectedNode.id)}
          warnings={(validation?.warnings || []).filter((w) => w.nodeId === selectedNode.id)}
          onClose={() => onSelectNode(null)}
          onChangeParams={actions.handleChangeParams}
          onDeleteNode={actions.handleDeleteNode}
          onRunSingle={handleRunSingle}
          onPickLocalFile={handlePickForNode}
          onCaptureBlender={handleCaptureForNode}
          onEditMultiview={onEditMultiview}
          onImportToBlender={onImportToBlender}
          onBeginViewportPlace={onBeginViewportPlace}
          onConvertAndExport={onConvertAndExport}
          onSaveToDisk={onSaveToDisk}
        />
      )}
    </div>
  );
};

export const CanvasEditor: React.FC<CanvasEditorProps> = (props) => (
  <ReactFlowProvider>
    <CanvasEditorInner {...props} />
  </ReactFlowProvider>
);
