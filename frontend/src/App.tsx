/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Top-level application shell composing bridge hooks, chrome, gallery, editor, and modals. */

import React, { useEffect, useMemo, useRef, useState } from "react";
import { WifiOff } from "lucide-react";
import { CanvasEditor } from "./components/CanvasEditor";
import { HomeView } from "./components/HomeView";
import { AutoConfirmModal, ImportWorkflowModal, SettingsModal } from "./components/Modals";
import { ToastStack } from "./components/ToastStack";
import { TopBar } from "./components/TopBar";
import { Viewer3DModal } from "./components/Viewer3DModal";
import { useCanvasBridge } from "./hooks/useCanvasBridge";
import { useProjectLifecycle } from "./hooks/useProjectLifecycle";
import { useResourceImport } from "./hooks/useResourceImport";
import { useRunController } from "./hooks/useRunController";
import { useToastStack } from "./hooks/useToastStack";
import { indexCatalogByType, mapNodeLabels } from "./utils/graph";
import type { AssetRecord, StorageStats } from "./types";

const BUSY_STATUS_LABELS: Record<string, string> = {
  queued: "排队中",
  running: "生成中",
  checking: "绑定体检",
  downloading: "下载落盘",
  retargeting: "动作迁移",
};

export const App: React.FC = () => {
  const [showSettings, setShowSettings] = useState(false);
  const [showImportModal, setShowImportModal] = useState(false);
  const [viewerAsset, setViewerAsset] = useState<AssetRecord | null>(null);

  const { toasts, pushToast, dismissToast } = useToastStack();

  // Indirection ref so project lifecycle can update bridge-owned storageStats cleanly.
  const setStorageStatsRef = useRef<(stats: StorageStats) => void>(() => {});
  const forwardStorageStats = useMemo(
    () => (stats: StorageStats) => setStorageStatsRef.current(stats),
    [],
  );

  const lifecycle = useProjectLifecycle({
    pushToast,
    onStorageStats: forwardStorageStats,
  });

  const bridge = useCanvasBridge({
    activeProjectRef: lifecycle.activeProjectRef,
    dirtyGraphRef: lifecycle.dirtyGraphRef,
    setProjects: lifecycle.setProjects,
    setNodeStates: lifecycle.setNodeStates,
    setAssets: lifecycle.setAssets,
    setLatestRun: lifecycle.setLatestRun,
    setValidation: lifecycle.setValidation,
    attachAssetsToCanvas: lifecycle.attachAssetsToCanvas,
    pushToast,
  });
  setStorageStatsRef.current = bridge.setStorageStats;

  useResourceImport({
    activeProjectRef: lifecycle.activeProjectRef,
    applyBundle: lifecycle.applyBundle,
    refreshProjectsList: lifecycle.refreshProjectsList,
    attachAssetsToCanvas: lifecycle.attachAssetsToCanvas,
    pushToast,
  });

  const runner = useRunController({
    activeProjectRef: lifecycle.activeProjectRef,
    pendingPickerTargetRef: bridge.pendingPickerTargetRef,
    flushPendingSave: lifecycle.flushPendingSave,
    setLatestRun: lifecycle.setLatestRun,
    setNodeStates: lifecycle.setNodeStates,
    setValidation: lifecycle.setValidation,
    attachAssetsToCanvas: lifecycle.attachAssetsToCanvas,
    pushToast,
  });

  const catalogByType = useMemo(
    () => indexCatalogByType(bridge.catalog?.nodes),
    [bridge.catalog],
  );

  const isCanvasActive = Boolean(lifecycle.activeProject);
  const isEmbeddedEditor = bridge.windowMode === "editor";

  // Sync static outer shell atmosphere & host presentation mode (floating window vs Node Editor carrier).
  useEffect(() => {
    const shell = document.getElementById("nexus-shell");
    if (!shell) return;
    shell.classList.toggle("is-canvas-mode", isCanvasActive);
  }, [isCanvasActive]);

  useEffect(() => {
    document.documentElement.classList.toggle("is-embedded-editor", isEmbeddedEditor);
    const shell = document.getElementById("nexus-shell");
    if (shell) {
      shell.classList.toggle("is-embedded-editor", isEmbeddedEditor);
    }
  }, [isEmbeddedEditor]);

  const runningStageText = useMemo(() => {
    if (!lifecycle.activeProject) return "";
    for (const node of lifecycle.activeProject.graph.nodes) {
      const nr = lifecycle.nodeStates[node.id];
      if (nr && BUSY_STATUS_LABELS[nr.status]) {
        const label = catalogByType[node.type]?.shortLabel || catalogByType[node.type]?.label || "";
        return `${label} · ${BUSY_STATUS_LABELS[nr.status]}`;
      }
    }
    return lifecycle.latestRun?.status === "stopping" ? "正在停止后续节点" : "正在执行";
  }, [catalogByType, lifecycle.activeProject, lifecycle.latestRun?.status, lifecycle.nodeStates]);

  const pendingCredits = lifecycle.validation?.totalCredits ?? 0;

  return (
    <>
      <TopBar
        activeProject={lifecycle.activeProject}
        projects={lifecycle.projects}
        connection={bridge.connection}
        latestRun={lifecycle.latestRun}
        pendingCredits={pendingCredits}
        runningStageText={runningStageText}
        onExitProject={lifecycle.handleExitProject}
        onOpenProject={(pid) => void lifecycle.loadProjectById(pid)}
        onCreateBlank={() => void lifecycle.handleCreateProject()}
        onRenameProject={(pid, name) => void lifecycle.handleRenameProject(pid, name)}
        onExportWorkflowJson={() => void lifecycle.handleExportWorkflowJson()}
        onChangeRunMode={lifecycle.handleChangeRunMode}
        onRunWorkflow={() => void runner.handleRunWorkflow(undefined, false)}
        onContinueRun={(rid) => void runner.handleContinueRun(rid)}
        onStopRun={(rid) => void runner.handleStopRun(rid)}
        onOpenSettings={() => setShowSettings(true)}
      />

      {!bridge.connection.online && (
        <div className="offline-banner">
          <WifiOff size={14} />
          <span>
            Blender 当前已关闭联网权限，云端生成与余额刷新不可用；仍可浏览与导入本机已缓存资产。
          </span>
        </div>
      )}

      {bridge.bootLoading ? (
        <div className="viewer-overlay-msg">正在初始化 Nexus Tripo Canvas…</div>
      ) : bridge.bootError ? (
        <div className="viewer-overlay-msg is-error">{bridge.bootError}</div>
      ) : lifecycle.activeProject && bridge.catalog ? (
        <CanvasEditor
          key={lifecycle.activeProject.id}
          graph={lifecycle.activeProject.graph}
          catalog={bridge.catalog}
          nodeStates={lifecycle.nodeStates}
          assets={lifecycle.assets}
          validation={lifecycle.validation}
          latestRun={lifecycle.latestRun}
          selectedNodeId={lifecycle.selectedNodeId}
          onSelectNode={lifecycle.setSelectedNodeId}
          onGraphChange={lifecycle.handleGraphChange}
          onRunNodes={(ids) => void runner.handleRunWorkflow(ids, false)}
          onContinueRun={(rid) => void runner.handleContinueRun(rid)}
          onStopRun={(rid) => void runner.handleStopRun(rid)}
          onSelectCandidate={(nid, cid) => void runner.handleSelectCandidate(nid, cid)}
          onOpenViewer={(asset) => setViewerAsset(asset)}
          onImportToBlender={(aid, rt) => void runner.handleImportToBlender(aid, rt)}
          onBeginViewportPlace={(aid, ar) => void runner.handleBeginViewportPlace(aid, ar)}
          onSaveToDisk={(aid) => void runner.handleSaveAssetToDisk(aid)}
          onPickLocalFile={(nid, mk) => void runner.handlePickLocalFile(nid, mk)}
          onCaptureBlender={(nid, mode) => void runner.handleCaptureBlender(nid, mode)}
          onEditMultiview={(nid, v, p) => void runner.handleEditMultiview(nid, v, p)}
          onConvertAndExport={(nid, aid, p) => void runner.handleConvertAndExport(nid, aid, p)}
          onToast={pushToast}
        />
      ) : (
        <HomeView
          projects={lifecycle.projects}
          templates={bridge.templates}
          onCreateBlank={() => void lifecycle.handleCreateProject()}
          onCreateFromTemplate={(tid) => void lifecycle.handleCreateProject(tid)}
          onOpenProject={(pid) => void lifecycle.loadProjectById(pid)}
          onRenameProject={(pid, name) => void lifecycle.handleRenameProject(pid, name)}
          onDeleteProject={(pid) => void lifecycle.handleDeleteProject(pid)}
          onOpenImportModal={() => setShowImportModal(true)}
        />
      )}

      {showSettings && (
        <SettingsModal
          connection={bridge.connection}
          storageStats={bridge.storageStats}
          onClose={() => setShowSettings(false)}
          onSaveKey={bridge.handleSaveKey}
          onForgetKey={bridge.handleForgetKey}
          onRefreshBalance={bridge.handleRefreshBalance}
          onCleanupStorage={bridge.handleCleanupStorage}
        />
      )}

      {showImportModal && (
        <ImportWorkflowModal
          onClose={() => setShowImportModal(false)}
          onImport={lifecycle.handleImportWorkflowJson}
        />
      )}

      {runner.autoConfirm && lifecycle.activeProject && (
        <AutoConfirmModal
          quoteInfo={runner.autoConfirm.info}
          nodeLabels={mapNodeLabels(lifecycle.activeProject.graph.nodes, catalogByType)}
          onCancel={() => runner.setAutoConfirm(null)}
          onConfirm={() => {
            const targets = runner.autoConfirm?.targetNodeIds;
            runner.setAutoConfirm(null);
            void runner.handleRunWorkflow(targets, true);
          }}
        />
      )}

      {viewerAsset && (
        <Viewer3DModal
          asset={viewerAsset}
          onClose={() => setViewerAsset(null)}
          onImportToBlender={(aid, rt) => void runner.handleImportToBlender(aid, rt)}
          onBeginViewportPlace={(aid, ar) => void runner.handleBeginViewportPlace(aid, ar)}
        />
      )}

      <ToastStack toasts={toasts} onDismiss={dismissToast} />
    </>
  );
};
