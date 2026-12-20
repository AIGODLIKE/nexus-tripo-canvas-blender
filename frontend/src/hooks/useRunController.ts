/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Workflow execution, checkpoint resume/stop, candidate selection, and Blender I/O actions. */

import { useCallback, useState, type Dispatch, type MutableRefObject, type SetStateAction } from "react";
import { callAction, nextUid } from "../bridge";
import type {
  AssetRecord,
  NodeRunRecord,
  ProjectRecord,
  PushToastFn,
  RunRecord,
  RunWorkflowResponse,
  ValidationReport,
} from "../types";

export interface AutoConfirmState {
  info: RunWorkflowResponse;
  targetNodeIds?: string[];
}

interface UseRunControllerOptions {
  activeProjectRef: MutableRefObject<ProjectRecord | null>;
  pendingPickerTargetRef: MutableRefObject<Record<string, string | null>>;
  flushPendingSave: (force?: boolean) => Promise<void>;
  setLatestRun: Dispatch<SetStateAction<RunRecord | null>>;
  setNodeStates: Dispatch<SetStateAction<Record<string, NodeRunRecord>>>;
  setValidation: Dispatch<SetStateAction<ValidationReport | null>>;
  attachAssetsToCanvas: (
    incomingAssets: AssetRecord[],
    targetNodeId: string | null,
    preferredType: "upload" | "blender_scene",
  ) => void;
  pushToast: PushToastFn;
}

export function useRunController({
  activeProjectRef,
  pendingPickerTargetRef,
  flushPendingSave,
  setLatestRun,
  setNodeStates,
  setValidation,
  attachAssetsToCanvas,
  pushToast,
}: UseRunControllerOptions) {
  const [autoConfirm, setAutoConfirm] = useState<AutoConfirmState | null>(null);

  const handleRunWorkflow = useCallback(
    async (targetNodeIds?: string[], confirmed = false) => {
      const proj = activeProjectRef.current;
      if (!proj) return;
      try {
        await flushPendingSave(true);
        const res = await callAction<RunWorkflowResponse>("run_workflow", {
          projectId: proj.id,
          mode: proj.mode,
          ...(targetNodeIds ? { targetNodeIds } : {}),
          confirmed,
        });
        if (res.needsConfirmation) {
          setAutoConfirm({ info: res, targetNodeIds });
          return;
        }
        if (res.run) {
          setLatestRun(res.run);
          pushToast("info", `工作流已启动（预计 ${res.estimatedCredits} 积分）。`);
        }
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [activeProjectRef, flushPendingSave, pushToast, setLatestRun],
  );

  const handleContinueRun = useCallback(
    async (runId: string) => {
      try {
        await flushPendingSave(true);
        const res = await callAction<{ run: RunRecord }>("continue_run", { runId });
        setLatestRun(res.run);
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [flushPendingSave, pushToast, setLatestRun],
  );

  const handleStopRun = useCallback(
    async (runId: string) => {
      try {
        const res = await callAction<{ run: RunRecord }>("stop_run", { runId });
        setLatestRun(res.run);
        pushToast("warning", res.run.notice || "已停止调度后续节点，进行中的云端任务将继续完成。");
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [pushToast, setLatestRun],
  );

  const handleSelectCandidate = useCallback(
    async (nodeId: string, candidateId: string) => {
      const proj = activeProjectRef.current;
      if (!proj) return;
      try {
        const res = await callAction<{ nodeRun: NodeRunRecord; validation: ValidationReport }>(
          "select_candidate",
          { projectId: proj.id, nodeId, candidateId },
        );
        setNodeStates((prev) => ({ ...prev, [nodeId]: res.nodeRun }));
        setValidation(res.validation);
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [activeProjectRef, pushToast, setNodeStates, setValidation],
  );

  const handlePickLocalFile = useCallback(
    async (targetNodeId: string | null, mediaKind: "all" | "image" | "model") => {
      try {
        const requestId = nextUid("pick");
        pendingPickerTargetRef.current[requestId] = targetNodeId;
        await callAction("pick_local_file", {
          requestId,
          projectId: activeProjectRef.current?.id || "",
          mediaKind,
        });
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [activeProjectRef, pendingPickerTargetRef, pushToast],
  );

  const handleCaptureBlender = useCallback(
    async (targetNodeId: string | null, mode: "mesh" | "viewport") => {
      try {
        const action = mode === "mesh" ? "capture_blender_mesh" : "capture_blender_viewport";
        const res = await callAction<{ asset: AssetRecord; objectNames?: string[] }>(action, {
          projectId: activeProjectRef.current?.id || "",
        });
        attachAssetsToCanvas([res.asset], targetNodeId, "blender_scene");
        pushToast(
          "success",
          mode === "mesh"
            ? `已抓取选中网格：${res.asset.name}`
            : "已无损截取当前 3D 视口画面。",
        );
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [activeProjectRef, attachAssetsToCanvas, pushToast],
  );

  const handleEditMultiview = useCallback(
    async (nodeId: string, view: string, prompt: string) => {
      const proj = activeProjectRef.current;
      if (!proj) return;
      try {
        await flushPendingSave(false);
        const res = await callAction<{ run: RunRecord; nodeRun: NodeRunRecord }>("edit_multiview", {
          projectId: proj.id,
          nodeId,
          prompts: [{ view, prompt }],
        });
        setLatestRun(res.run);
        setNodeStates((prev) => ({ ...prev, [nodeId]: res.nodeRun }));
        pushToast("info", "已提交多视图局部微调任务（预计 5 积分）。");
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [activeProjectRef, flushPendingSave, pushToast, setLatestRun, setNodeStates],
  );

  const handleImportToBlender = useCallback(
    async (assetId: string, restoreTransform: boolean) => {
      try {
        const res = await callAction<{ objectNames: string[]; restoredTransform: boolean }>(
          "import_to_blender",
          { assetId, restoreTransform },
        );
        pushToast(
          "success",
          `已导入 Blender（${res.objectNames.length} 个对象）${
            res.restoredTransform ? "，已按原始坐标与比例回填" : ""
          }。`,
        );
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [pushToast],
  );

  const handleBeginViewportPlace = useCallback(
    async (assetId: string, autoRestore: boolean) => {
      try {
        await callAction("begin_viewport_place", { assetId, autoRestore });
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [pushToast],
  );

  const handleSaveAssetToDisk = useCallback(
    async (assetId: string) => {
      try {
        await callAction("save_asset_to_disk", { assetId });
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [pushToast],
  );

  const handleConvertAndExport = useCallback(
    async (nodeId: string, assetId: string, params: Record<string, unknown>) => {
      const proj = activeProjectRef.current;
      if (!proj) return;
      try {
        await flushPendingSave(true);
        const res = await callAction<{
          run: RunRecord;
          nodeRun: NodeRunRecord;
          effectiveFormat: string;
          warnings: string[];
        }>("convert_and_export", {
          projectId: proj.id,
          nodeId,
          assetId,
          format: params.format || "GLTF",
          flattenBottom: Boolean(params.flatten_bottom),
          quad: Boolean(params.quad),
          pivotToCenterBottom: Boolean(params.pivot_to_center_bottom),
          fbxPreset: params.fbx_preset || "blender",
          textureSize: params.texture_size || 4096,
          textureFormat: params.texture_format || "JPEG",
          bake: params.bake !== false,
          exportOrientation: params.export_orientation || "+x",
          faceLimit: params.face_limit ?? null,
        });
        setLatestRun(res.run);
        setNodeStates((prev) => ({ ...prev, [nodeId]: res.nodeRun }));
        if (res.warnings?.length) {
          pushToast("warning", res.warnings[0]);
        } else {
          pushToast("info", `已提交格式转换任务（目标格式 ${res.effectiveFormat}，预计 10 积分）。`);
        }
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [activeProjectRef, flushPendingSave, pushToast, setLatestRun, setNodeStates],
  );

  return {
    autoConfirm,
    setAutoConfirm,
    handleRunWorkflow,
    handleContinueRun,
    handleStopRun,
    handleSelectCandidate,
    handlePickLocalFile,
    handleCaptureBlender,
    handleEditMultiview,
    handleImportToBlender,
    handleBeginViewportPlace,
    handleSaveAssetToDisk,
    handleConvertAndExport,
  };
}
