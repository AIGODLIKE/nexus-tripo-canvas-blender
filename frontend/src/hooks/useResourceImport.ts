/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Host-level drag/drop & Ctrl+V paste resource import hook with 100ms image lease safety. */

import { useEffect, type MutableRefObject } from "react";
import {
  callAction,
  callActionWithResource,
  extractImageBytesFallback,
  getWebUI,
  hasNexusHost,
  subscribeHostImports,
  waitBridgeReady,
} from "../bridge";
import type { AssetRecord, ProjectBundle, ProjectRecord, PushToastFn } from "../types";

interface UseResourceImportOptions {
  activeProjectRef: MutableRefObject<ProjectRecord | null>;
  applyBundle: (bundle: ProjectBundle) => void;
  refreshProjectsList: () => Promise<void>;
  attachAssetsToCanvas: (
    incomingAssets: AssetRecord[],
    targetNodeId: string | null,
    preferredType: "upload" | "blender_scene",
  ) => void;
  pushToast: PushToastFn;
}

export function useResourceImport({
  activeProjectRef,
  applyBundle,
  refreshProjectsList,
  attachAssetsToCanvas,
  pushToast,
}: UseResourceImportOptions): void {
  useEffect(() => {
    if (!hasNexusHost()) {
      return;
    }

    let alive = true;
    let cleanup: (() => void) | null = null;

    const attach = async () => {
      try {
        await waitBridgeReady();
        if (!alive) return;

        cleanup = await subscribeHostImports(async (importEv) => {
          if (!alive) return;

          if (importEv.rejected?.length) {
            pushToast(
              "warning",
              importEv.rejected[0].message || "部分拖入文件超出类型或大小限制。",
            );
          }

          // Workflow JSON drop (allowed on HomeView and CanvasEditor).
          for (const txt of importEv.texts || []) {
            if (txt.item.name.toLowerCase().endsWith(".json")) {
              try {
                const bundle = await callAction<ProjectBundle>("import_workflow_json", {
                  workflow: txt.text,
                });
                if (!alive) return;
                applyBundle(bundle);
                void refreshProjectsList();
                pushToast("success", `已导入工作流：${bundle.project.name}`);
                return;
              } catch (err) {
                pushToast("error", err instanceof Error ? err.message : String(err));
              }
            }
          }

          const imageEntries = importEv.images || [];
          const binaryEntries = importEv.binaries || [];
          if (imageEntries.length === 0 && binaryEntries.length === 0) {
            return;
          }

          // Reject non-workflow asset drops on HomeView BEFORE reading/uploading.
          const currentProj = activeProjectRef.current;
          if (!currentProj) {
            pushToast("warning", "请先打开或新建一个画布项目，再拖入图片或模型素材。");
            return;
          }

          // Immediately read ALL imported images & binaries into memory in parallel
          // before any upload_resource RPC so Nexus's 100ms image lease never expires.
          const webui = getWebUI();
          const [preparedImages, preparedBinaries] = await Promise.all([
            Promise.all(
              imageEntries.map(async (imgEntry) => {
                try {
                  let buf: ArrayBuffer;
                  try {
                    buf = await webui.resource.arrayBuffer(imgEntry.ref);
                  } catch {
                    buf = await extractImageBytesFallback(imgEntry.image);
                  }
                  return {
                    ok: true as const,
                    buf,
                    mime: imgEntry.item.mime || "image/png",
                    name: imgEntry.item.name || "pasted_image.png",
                    mediaKind: "image" as const,
                  };
                } catch (err) {
                  return {
                    ok: false as const,
                    error: err instanceof Error ? err.message : String(err),
                  };
                }
              }),
            ),
            Promise.all(
              binaryEntries.map(async (binEntry) => {
                try {
                  const buf = await webui.resource.arrayBuffer(binEntry.ref);
                  return {
                    ok: true as const,
                    buf,
                    mime: binEntry.item.mime || "application/octet-stream",
                    name: binEntry.item.name || "dropped_model.glb",
                    mediaKind: "model" as const,
                  };
                } catch (err) {
                  return {
                    ok: false as const,
                    error: err instanceof Error ? err.message : String(err),
                  };
                }
              }),
            ),
          ]);

          const projId = currentProj.id;
          const uploadedAssets: AssetRecord[] = [];
          for (const item of [...preparedImages, ...preparedBinaries]) {
            if (!alive) return;
            if (!item.ok) {
              pushToast("error", item.error);
              continue;
            }
            try {
              const res = await callActionWithResource<{ asset: AssetRecord }>(
                "upload_resource",
                item.buf,
                item.mime,
                { projectId: projId, name: item.name, mediaKind: item.mediaKind },
              );
              uploadedAssets.push(res.asset);
            } catch (err) {
              pushToast("error", err instanceof Error ? err.message : String(err));
            }
          }

          if (alive && uploadedAssets.length > 0 && activeProjectRef.current?.id === projId) {
            attachAssetsToCanvas(uploadedAssets, null, "upload");
            if (uploadedAssets.length === 1) {
              pushToast("success", `已接收素材：${uploadedAssets[0].name}`);
            } else {
              pushToast("success", `已接收 ${uploadedAssets.length} 个素材并添加至画布。`);
            }
          }
        });
      } catch {
        // Bootstrap hook reports host connectivity errors.
      }
    };

    void attach();
    return () => {
      alive = false;
      if (cleanup) cleanup();
    };
  }, [activeProjectRef, applyBundle, attachAssetsToCanvas, pushToast, refreshProjectsList]);
}
