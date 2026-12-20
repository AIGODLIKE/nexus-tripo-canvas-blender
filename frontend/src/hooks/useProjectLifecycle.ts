/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Active project state, debounced graph persistence, and project CRUD / asset attachment. */

import { useCallback, useEffect, useRef, useState } from "react";
import { callAction, getWebUI, nextUid } from "../bridge";
import type {
  AssetRecord,
  GraphNode,
  NodeRunRecord,
  ProjectBundle,
  ProjectRecord,
  ProjectSummary,
  PushToastFn,
  RunMode,
  RunRecord,
  StorageStats,
  ValidationReport,
  WorkflowGraph,
} from "../types";

interface UseProjectLifecycleOptions {
  pushToast: PushToastFn;
  onStorageStats: (stats: StorageStats) => void;
}

export function useProjectLifecycle({ pushToast, onStorageStats }: UseProjectLifecycleOptions) {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [activeProject, setActiveProject] = useState<ProjectRecord | null>(null);
  const [nodeStates, setNodeStates] = useState<Record<string, NodeRunRecord>>({});
  const [assets, setAssets] = useState<Record<string, AssetRecord>>({});
  const [latestRun, setLatestRun] = useState<RunRecord | null>(null);
  const [validation, setValidation] = useState<ValidationReport | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const activeProjectRef = useRef<ProjectRecord | null>(null);
  activeProjectRef.current = activeProject;
  const selectedNodeRef = useRef<string | null>(null);
  selectedNodeRef.current = selectedNodeId;
  const saveTimerRef = useRef<number | null>(null);
  const dirtyGraphRef = useRef(false);

  useEffect(() => {
    return () => {
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
      }
    };
  }, []);

  const applyBundle = useCallback(
    (bundle: ProjectBundle) => {
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
        saveTimerRef.current = null;
      }
      dirtyGraphRef.current = false;
      activeProjectRef.current = bundle.project;
      setActiveProject(bundle.project);
      setNodeStates(bundle.nodeStates || {});
      setAssets(bundle.assets || {});
      setLatestRun(bundle.latestRun || null);
      setValidation(bundle.validation || null);
      if (bundle.storageStats) {
        onStorageStats(bundle.storageStats);
      }
      setSelectedNodeId(null);
    },
    [onStorageStats],
  );

  const refreshProjectsList = useCallback(async () => {
    try {
      const res = await callAction<{ projects: ProjectSummary[] }>("list_projects");
      setProjects(res.projects);
    } catch {
      // Ignore transient refresh failures.
    }
  }, []);

  // Persist graph with 400ms debounce (refreshes stale & quotes, NEVER auto-runs).
  const scheduleGraphSave = useCallback(
    (projectId: string, graph: WorkflowGraph, mode?: RunMode) => {
      dirtyGraphRef.current = true;
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
      }
      saveTimerRef.current = window.setTimeout(async () => {
        saveTimerRef.current = null;
        dirtyGraphRef.current = false;
        try {
          const res = await callAction<{ project: ProjectRecord; validation: ValidationReport }>(
            "save_graph",
            { projectId, graph, ...(mode ? { mode } : {}) },
          );
          if (activeProjectRef.current?.id === projectId) {
            setValidation(res.validation);
          }
        } catch (err) {
          pushToast("error", `保存画布失败：${err instanceof Error ? err.message : String(err)}`);
        }
      }, 400);
    },
    [pushToast],
  );

  const flushPendingSave = useCallback(async (force = false) => {
    const proj = activeProjectRef.current;
    if (!proj) return;
    const hadPending = saveTimerRef.current !== null || dirtyGraphRef.current;
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    if (!force && !hadPending) {
      return;
    }
    dirtyGraphRef.current = false;
    const res = await callAction<{ project: ProjectRecord; validation: ValidationReport }>(
      "save_graph",
      {
        projectId: proj.id,
        graph: proj.graph,
        mode: proj.mode,
      },
    );
    if (activeProjectRef.current?.id === proj.id) {
      setValidation(res.validation);
    }
  }, []);

  const handleGraphChange = useCallback(
    (nextGraph: WorkflowGraph) => {
      setActiveProject((prev) => {
        if (!prev) return prev;
        const updated: ProjectRecord = { ...prev, graph: nextGraph };
        activeProjectRef.current = updated;
        scheduleGraphSave(prev.id, nextGraph, prev.mode);
        return updated;
      });
    },
    [scheduleGraphSave],
  );

  const handleChangeRunMode = useCallback(
    (mode: RunMode) => {
      setActiveProject((prev) => {
        if (!prev || prev.mode === mode) return prev;
        const updated: ProjectRecord = { ...prev, mode };
        activeProjectRef.current = updated;
        scheduleGraphSave(prev.id, prev.graph, mode);
        return updated;
      });
    },
    [scheduleGraphSave],
  );

  const handleExitProject = useCallback(() => {
    void flushPendingSave(false)
      .catch(() => {})
      .finally(() => {
        activeProjectRef.current = null;
        setActiveProject(null);
        setSelectedNodeId(null);
        void refreshProjectsList();
      });
  }, [flushPendingSave, refreshProjectsList]);

  const loadProjectById = useCallback(
    async (projectId: string) => {
      try {
        const bundle = await callAction<ProjectBundle>("load_project", { projectId });
        applyBundle(bundle);
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [applyBundle, pushToast],
  );

  const handleCreateProject = useCallback(
    async (templateId?: string) => {
      try {
        const bundle = await callAction<ProjectBundle>(
          "create_project",
          templateId ? { templateId } : { name: "新建画布" },
        );
        applyBundle(bundle);
        void refreshProjectsList();
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [applyBundle, pushToast, refreshProjectsList],
  );

  const handleRenameProject = useCallback(
    async (projectId: string, nextName: string) => {
      try {
        const res = await callAction<{ project: ProjectRecord }>("rename_project", {
          projectId,
          name: nextName,
        });
        setActiveProject((prev) => {
          if (!prev || prev.id !== projectId) return prev;
          const updated: ProjectRecord = {
            ...prev,
            name: res.project.name,
            updatedAt: res.project.updatedAt,
          };
          activeProjectRef.current = updated;
          return updated;
        });
        void refreshProjectsList();
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [pushToast, refreshProjectsList],
  );

  const handleDeleteProject = useCallback(
    async (projectId: string) => {
      try {
        const res = await callAction<{ projects: ProjectSummary[]; storageStats: StorageStats }>(
          "delete_project",
          { projectId },
        );
        setProjects(res.projects);
        onStorageStats(res.storageStats);
        if (activeProjectRef.current?.id === projectId) {
          activeProjectRef.current = null;
          setActiveProject(null);
          setSelectedNodeId(null);
        }
        pushToast("success", "项目及未引用缓存已删除。");
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [onStorageStats, pushToast],
  );

  const handleExportWorkflowJson = useCallback(async () => {
    const proj = activeProjectRef.current;
    if (!proj) return;
    try {
      await flushPendingSave(false);
      const res = await callAction<{ jsonText: string; workflow: { name: string } }>(
        "export_workflow_json",
        { projectId: proj.id },
      );
      const webui = getWebUI();
      if (!webui.resourceIO) {
        pushToast("error", "当前宿主未启用本地文件导出能力。");
        return;
      }
      const saved = await webui.resourceIO.saveText(res.jsonText, {
        name: `${proj.name || "workflow"}.json`,
        mime: "application/json",
      });
      if (saved.ok) {
        pushToast("success", `工作流模板已导出：${saved.fileName || "workflow.json"}`);
      } else if (!saved.cancelled) {
        pushToast("error", saved.message || "导出工作流模板失败。");
      }
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : String(err));
    }
  }, [flushPendingSave, pushToast]);

  const handleImportWorkflowJson = useCallback(
    async (jsonText: string) => {
      try {
        const bundle = await callAction<ProjectBundle>("import_workflow_json", {
          workflow: jsonText,
        });
        applyBundle(bundle);
        void refreshProjectsList();
        pushToast("success", `已导入工作流：${bundle.project.name}`);
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        pushToast("error", msg);
        throw new Error(msg);
      }
    },
    [applyBundle, pushToast, refreshProjectsList],
  );

  const attachAssetsToCanvas = useCallback(
    (
      incomingAssets: AssetRecord[],
      targetNodeId: string | null,
      preferredType: "upload" | "blender_scene",
    ) => {
      if (incomingAssets.length === 0) return;
      setAssets((prev) => {
        const next = { ...prev };
        for (const asset of incomingAssets) {
          next[asset.id] = asset;
        }
        return next;
      });

      let lastCreatedId: string | null = null;
      setActiveProject((prev) => {
        if (!prev) return prev;
        let nodes = [...prev.graph.nodes];

        if (incomingAssets.length === 1) {
          const asset = incomingAssets[0];
          const isModel = ["model", "parts_model", "rigged_model"].includes(asset.kind);
          const explicitTarget = targetNodeId
            ? nodes.find((n) => n.id === targetNodeId && n.type === preferredType)
            : null;
          const emptySelectedTarget =
            !explicitTarget && selectedNodeRef.current
              ? nodes.find(
                  (n) =>
                    n.id === selectedNodeRef.current &&
                    n.type === preferredType &&
                    !n.params?.assetId,
                )
              : null;
          const existing = explicitTarget || emptySelectedTarget;

          if (existing) {
            const patch =
              preferredType === "upload"
                ? { media_kind: isModel ? "model" : "image", assetId: asset.id }
                : { capture_mode: isModel ? "mesh" : "viewport", assetId: asset.id };
            nodes = nodes.map((n) =>
              n.id === existing.id ? { ...n, params: { ...n.params, ...patch } } : n,
            );
          } else {
            const newId = nextUid(`n_${preferredType}`);
            const offset = (nodes.length % 6) * 36;
            const newNode: GraphNode = {
              id: newId,
              type: preferredType,
              pos: { x: 120 + offset, y: 120 + offset },
              params:
                preferredType === "upload"
                  ? {
                      media_kind: isModel ? "model" : "image",
                      auto_import: false,
                      assetId: asset.id,
                    }
                  : {
                      capture_mode: isModel ? "mesh" : "viewport",
                      normalize_import: isModel,
                      assetId: asset.id,
                    },
            };
            nodes.push(newNode);
            lastCreatedId = newId;
          }
        } else {
          const baseIndex = nodes.length;
          incomingAssets.forEach((asset, idx) => {
            const isModel = ["model", "parts_model", "rigged_model"].includes(asset.kind);
            const newId = nextUid(`n_${preferredType}`);
            const col = idx % 3;
            const row = Math.floor(idx / 3);
            const offset = (baseIndex % 4) * 28;
            const newNode: GraphNode = {
              id: newId,
              type: preferredType,
              pos: { x: 120 + offset + col * 310, y: 120 + offset + row * 260 },
              params:
                preferredType === "upload"
                  ? {
                      media_kind: isModel ? "model" : "image",
                      auto_import: false,
                      assetId: asset.id,
                    }
                  : {
                      capture_mode: isModel ? "mesh" : "viewport",
                      normalize_import: isModel,
                      assetId: asset.id,
                    },
            };
            nodes.push(newNode);
            lastCreatedId = newId;
          });
        }

        const nextGraph: WorkflowGraph = { ...prev.graph, nodes };
        const updated: ProjectRecord = { ...prev, graph: nextGraph };
        activeProjectRef.current = updated;
        scheduleGraphSave(prev.id, nextGraph, prev.mode);
        return updated;
      });

      if (lastCreatedId) {
        setSelectedNodeId(lastCreatedId);
      }
    },
    [scheduleGraphSave],
  );

  return {
    projects,
    setProjects,
    activeProject,
    activeProjectRef,
    dirtyGraphRef,
    nodeStates,
    setNodeStates,
    assets,
    setAssets,
    latestRun,
    setLatestRun,
    validation,
    setValidation,
    selectedNodeId,
    setSelectedNodeId,
    applyBundle,
    refreshProjectsList,
    flushPendingSave,
    handleGraphChange,
    handleChangeRunMode,
    handleExitProject,
    loadProjectById,
    handleCreateProject,
    handleRenameProject,
    handleDeleteProject,
    handleExportWorkflowJson,
    handleImportWorkflowJson,
    attachAssetsToCanvas,
  };
}
