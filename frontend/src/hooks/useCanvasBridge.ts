/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Host bootstrap, bridge event subscriptions, connection credentials, and storage controls. */

import { useCallback, useEffect, useRef, useState, type Dispatch, type MutableRefObject, type SetStateAction } from "react";
import {
  callAction,
  hasNexusHost,
  subscribeConnectionUpdate,
  subscribeFilePicked,
  subscribeFileSaved,
  subscribeRunUpdate,
  subscribeViewportPlaceDone,
  waitBridgeReady,
} from "../bridge";
import type {
  AssetRecord,
  BootstrapData,
  CatalogData,
  ConnectionSnapshot,
  NodeRunRecord,
  ProjectBundle,
  ProjectRecord,
  ProjectSummary,
  PushToastFn,
  RunRecord,
  StorageStats,
  TemplateSummary,
  ValidationReport,
  WindowMode,
} from "../types";

const EMPTY_CONNECTION: ConnectionSnapshot = {
  connected: false,
  region: null,
  source: null,
  online: true,
  balance: null,
  frozen: null,
  error: "",
};

const EMPTY_STORAGE: StorageStats = {
  totalBytes: 0,
  assetCount: 0,
  projectBytes: 0,
  unusedCandidateBytes: 0,
  unusedCandidateCount: 0,
};

interface UseCanvasBridgeOptions {
  activeProjectRef: MutableRefObject<ProjectRecord | null>;
  dirtyGraphRef: MutableRefObject<boolean>;
  setProjects: Dispatch<SetStateAction<ProjectSummary[]>>;
  setNodeStates: Dispatch<SetStateAction<Record<string, NodeRunRecord>>>;
  setAssets: Dispatch<SetStateAction<Record<string, AssetRecord>>>;
  setLatestRun: Dispatch<SetStateAction<RunRecord | null>>;
  setValidation: Dispatch<SetStateAction<ValidationReport | null>>;
  attachAssetsToCanvas: (
    incomingAssets: AssetRecord[],
    targetNodeId: string | null,
    preferredType: "upload" | "blender_scene",
  ) => void;
  pushToast: PushToastFn;
}

export function useCanvasBridge({
  activeProjectRef,
  dirtyGraphRef,
  setProjects,
  setNodeStates,
  setAssets,
  setLatestRun,
  setValidation,
  attachAssetsToCanvas,
  pushToast,
}: UseCanvasBridgeOptions) {
  const [bootLoading, setBootLoading] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [catalog, setCatalog] = useState<CatalogData | null>(null);
  const [templates, setTemplates] = useState<TemplateSummary[]>([]);
  const [connection, setConnection] = useState<ConnectionSnapshot>(EMPTY_CONNECTION);
  const [storageStats, setStorageStats] = useState<StorageStats>(EMPTY_STORAGE);
  const [windowMode, setWindowMode] = useState<WindowMode>("floating");

  const pendingPickerTargetRef = useRef<Record<string, string | null>>({});
  const refreshSeqRef = useRef(0);

  useEffect(() => {
    let alive = true;
    const cleanups: Array<() => void> = [];

    const init = async () => {
      if (!hasNexusHost()) {
        setBootLoading(false);
        setBootError("未检测到 Blender Nexus UI Web 宿主，请在 Blender 内打开本窗口。");
        return;
      }
      try {
        await waitBridgeReady();
        const boot = await callAction<BootstrapData>("bootstrap");
        if (!alive) return;

        setCatalog(boot.catalog);
        setTemplates(boot.templates);
        setProjects(boot.projects);
        setConnection(boot.connection);
        setStorageStats(boot.storageStats);
        setWindowMode(boot.windowMode === "editor" ? "editor" : "floating");
        setBootLoading(false);

        if (boot.resumedNodeRunIds.length > 0) {
          pushToast(
            "info",
            `已自动续接 ${boot.resumedNodeRunIds.length} 个未完成的云端任务（不会重复扣费）。`,
          );
        }

        const runSub = await subscribeRunUpdate((ev) => {
          if (!alive) return;
          const curProj = activeProjectRef.current;
          if (!curProj || ev.projectId !== curProj.id) return;
          if (ev.run) setLatestRun(ev.run);
          if (ev.nodeRun) {
            setNodeStates((prev) => ({ ...prev, [ev.nodeRun!.nodeId]: ev.nodeRun! }));
            if (ev.nodeRun.status === "succeeded" || ev.nodeRun.status === "failed") {
              refreshSeqRef.current += 1;
              const reqSeq = refreshSeqRef.current;
              void callAction<ProjectBundle>("load_project", { projectId: curProj.id })
                .then((b) => {
                  if (
                    !alive ||
                    reqSeq !== refreshSeqRef.current ||
                    activeProjectRef.current?.id !== curProj.id
                  ) {
                    return;
                  }
                  setAssets(b.assets || {});
                  if (!dirtyGraphRef.current) {
                    setValidation(b.validation || null);
                  }
                  if (b.storageStats) setStorageStats(b.storageStats);
                })
                .catch(() => {});
              void callAction<ConnectionSnapshot>("connection_status")
                .then((c) => {
                  if (alive) setConnection(c);
                })
                .catch(() => {});
            }
          }
        });
        if (runSub) cleanups.push(() => void runSub.release());

        const connSub = await subscribeConnectionUpdate((snap) => {
          if (alive) setConnection(snap);
        });
        if (connSub) cleanups.push(() => void connSub.release());

        const pickSub = await subscribeFilePicked((ev) => {
          if (!alive) return;
          const targetNodeId = pendingPickerTargetRef.current[ev.requestId] ?? null;
          delete pendingPickerTargetRef.current[ev.requestId];
          if (ev.cancelled) return;
          if (!ev.ok || !ev.asset) {
            pushToast("error", ev.error || "选择本机文件失败。");
            return;
          }
          attachAssetsToCanvas([ev.asset], targetNodeId, "upload");
          pushToast("success", `已载入素材：${ev.asset.name}`);
        });
        if (pickSub) cleanups.push(() => void pickSub.release());

        const saveSub = await subscribeFileSaved((ev) => {
          if (!alive || ev.cancelled) return;
          if (ev.ok) {
            pushToast("success", `文件已保存到本机：${ev.fileName || ""}`);
          } else {
            pushToast("error", ev.error || "保存文件失败。");
          }
        });
        if (saveSub) cleanups.push(() => void saveSub.release());

        const placeSub = await subscribeViewportPlaceDone((ev) => {
          if (!alive) return;
          if (ev.status === "placed") {
            pushToast(
              "success",
              `已放入 3D 视口：${(ev.objectNames || []).slice(0, 3).join("、") || "模型"}`,
            );
          } else if (ev.status === "error" && ev.error) {
            pushToast("error", ev.error);
          } else if (ev.error) {
            pushToast("info", ev.error);
          }
        });
        if (placeSub) cleanups.push(() => void placeSub.release());
      } catch (err) {
        if (!alive) return;
        setBootLoading(false);
        setBootError(err instanceof Error ? err.message : String(err));
      }
    };

    void init();
    return () => {
      alive = false;
      for (const fn of cleanups) {
        fn();
      }
    };
  }, [
    activeProjectRef,
    attachAssetsToCanvas,
    dirtyGraphRef,
    pushToast,
    setAssets,
    setLatestRun,
    setNodeStates,
    setProjects,
    setValidation,
  ]);

  const handleSaveKey = useCallback(
    async (region: "global" | "cn", secret: string) => {
      try {
        const snap = await callAction<ConnectionSnapshot>("save_key", { region, secret });
        setConnection(snap);
        pushToast("success", "API 密钥已安全保存到本机系统凭据库。");
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : String(err));
      }
    },
    [pushToast],
  );

  const handleForgetKey = useCallback(async () => {
    try {
      const snap = await callAction<ConnectionSnapshot>("forget_key");
      setConnection(snap);
      pushToast("info", "已从本机移除保存的 API 密钥。");
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : String(err));
    }
  }, [pushToast]);

  const handleRefreshBalance = useCallback(async () => {
    try {
      const res = await callAction<{ balance: number; frozen: number }>("refresh_balance");
      setConnection((prev) => ({
        ...prev,
        balance: res.balance,
        frozen: res.frozen,
        error: "",
      }));
      pushToast("success", `当前余额：${res.balance.toFixed(2)} 积分`);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : String(err));
    }
  }, [pushToast]);

  const handleCleanupStorage = useCallback(async () => {
    try {
      const res = await callAction<{ deletedCount: number; stats: StorageStats }>(
        "cleanup_storage",
        { projectId: activeProjectRef.current?.id || null, unusedCandidatesOnly: true },
      );
      setStorageStats(res.stats);
      pushToast("success", `已清理 ${res.deletedCount} 个未选候选缓存文件。`);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : String(err));
    }
  }, [activeProjectRef, pushToast]);

  return {
    bootLoading,
    bootError,
    catalog,
    templates,
    connection,
    storageStats,
    windowMode,
    setStorageStats,
    pendingPickerTargetRef,
    handleSaveKey,
    handleForgetKey,
    handleRefreshBalance,
    handleCleanupStorage,
  };
}
