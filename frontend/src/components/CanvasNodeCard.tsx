/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** 1:1 pure-art square workflow node card with external category pill, hover dock, and '+' adder. */

import React, { useEffect, useState } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import {
  AlertCircle,
  Box,
  Camera,
  Download,
  FolderOpen,
  Loader2,
  Maximize2,
  MousePointerClick,
  Play,
  Plus,
  Save,
} from "lucide-react";
import { getAssetUrl } from "../bridge";
import { TripoCoin } from "./TripoCoin";
import {
  BLENDER_IMPORT_BLOCKED_TIP,
  canViewInThree,
  is3DAsset,
  isBlenderImportable,
} from "../utils/assets";
import { PORT_TYPE_LABELS, resolveOutputPortType, summarizeNodeSpec } from "../utils/graph";
import { renderNodeIcon } from "../utils/nodeIcons";
import type {
  AssetRecord,
  CompatibleNextNode,
  NodeRunRecord,
  NodeSpec,
  ValidationIssue,
} from "../types";

export interface CanvasNodeData extends Record<string, unknown> {
  nodeId: string;
  spec: NodeSpec;
  params: Record<string, unknown>;
  nodeRun?: NodeRunRecord;
  asset?: AssetRecord;
  quote: number;
  isStale: boolean;
  isPausedHere: boolean;
  projectBusy: boolean;
  errors: ValidationIssue[];
  compatibleNext: CompatibleNextNode[];
  onRunSingle: (nodeId: string) => void;
  onSelectCandidate: (nodeId: string, candidateId: string) => void;
  onOpenViewer: (asset: AssetRecord) => void;
  onImportToBlender: (assetId: string, restoreTransform: boolean) => void;
  onBeginViewportPlace: (assetId: string, autoRestore: boolean) => void;
  onSaveToDisk: (assetId: string) => void;
  onQuickAddNext: (
    srcNodeId: string,
    srcPortId: string,
    nextType: string,
    dstPortId: string,
  ) => void;
  onPickLocalFile: (nodeId: string, mediaKind: "image" | "model") => void;
  onCaptureBlender: (nodeId: string, mode: "mesh" | "viewport") => void;
}

const STATUS_LABELS: Record<string, string> = {
  idle: "未运行",
  queued: "排队中",
  running: "运行中",
  checking: "绑定体检",
  downloading: "下载落盘",
  retargeting: "动作迁移",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

const BUSY_STATUSES = new Set(["queued", "running", "checking", "downloading", "retargeting"]);

const VIEW_LABELS: Array<[string, string]> = [
  ["front", "正"],
  ["left", "左"],
  ["back", "背"],
  ["right", "右"],
];

function shortPortLabel(label: string): string {
  return label.replace(/（.*?）/g, "").trim() || label;
}

function isImageStageNode(spec: NodeSpec, params: Record<string, unknown>, asset?: AssetRecord): boolean {
  if (asset) {
    return asset.kind === "image";
  }
  if (spec.type === "generate_image") return true;
  if (spec.type === "upload") return params.media_kind !== "model";
  if (spec.type === "blender_scene") return params.capture_mode === "viewport";
  return false;
}

function emptyHintForNode(spec: NodeSpec, params: Record<string, unknown>): string {
  if (spec.type === "upload") {
    return params.media_kind === "model" ? "拖入或选择三维模型" : "点击或拖入参考图";
  }
  if (spec.type === "blender_scene") {
    return params.capture_mode === "viewport" ? "截取 Blender 3D 视口" : "抓取 Blender 选中模型";
  }
  if (typeof params.prompt === "string" && params.prompt.trim()) {
    return params.prompt.trim();
  }
  if (spec.type === "output") {
    return params.output_mode === "convert_export"
      ? `转换导出 ${String(params.quad ? "FBX" : params.format || "GLTF")}`
      : "连接上游后直通 Blender";
  }
  return "等待上游输入";
}

export const CanvasNodeCard: React.FC<NodeProps> = React.memo(({ data, selected }) => {
  const d = data as unknown as CanvasNodeData;
  const {
    nodeId,
    spec,
    params,
    nodeRun,
    asset,
    quote,
    isStale,
    isPausedHere,
    projectBusy,
    errors,
    compatibleNext,
  } = d;

  const [thumbUrl, setThumbUrl] = useState<string | null>(null);
  const [mvUrls, setMvUrls] = useState<Record<string, string>>({});
  const [showQuickAdd, setShowQuickAdd] = useState(false);

  const assetId = asset?.id || null;
  const assetKind = asset?.kind || null;
  const isMultiview = assetKind === "multiview";

  useEffect(() => {
    let alive = true;
    // Clear previous preview immediately so replacing an asset never flashes stale imagery.
    setThumbUrl(null);
    setMvUrls({});
    if (!assetId) {
      return;
    }
    if (isMultiview) {
      void Promise.all(
        VIEW_LABELS.map(async ([slot]) => {
          const url = await getAssetUrl(assetId, slot);
          return [slot, url] as const;
        }),
      ).then((entries) => {
        if (!alive) return;
        const map: Record<string, string> = {};
        for (const [slot, url] of entries) {
          if (url) map[slot] = url;
        }
        setMvUrls(map);
      });
    } else {
      const slot = assetKind === "image" ? "main" : "preview";
      void getAssetUrl(assetId, slot).then((url) => {
        if (alive) setThumbUrl(url);
      });
    }
    return () => {
      alive = false;
    };
  }, [assetId, assetKind, isMultiview]);

  const rawStatus = nodeRun?.status || "idle";
  const effectiveStatus = isStale && rawStatus === "succeeded" ? "stale" : rawStatus;
  const isBusy = BUSY_STATUSES.has(rawStatus);
  const progress = isBusy ? Math.max(4, nodeRun?.progress || 0) : rawStatus === "succeeded" ? 100 : 0;

  const outType = resolveOutputPortType(spec, params);
  const outPort = spec.outputs[0] || null;
  const candidates = nodeRun?.candidates || [];
  const hasError = errors.length > 0 || rawStatus === "failed";
  const errorText = nodeRun?.error || errors[0]?.message || "";
  const restoreTransform = Boolean(params.restore_transform);
  const autoRestore = Boolean(params.auto_restore);
  const trisCount = asset && is3DAsset(asset) ? asset.equivalentTriangles || asset.triCount : 0;
  const importable = isBlenderImportable(asset);
  const showBlenderActions = Boolean(asset && (is3DAsset(asset) || asset.kind === "image"));
  const imageStage = isImageStageNode(spec, params, asset);
  const specSummary = summarizeNodeSpec(spec, params);

  const topRightStatus = isPausedHere
    ? { label: "检查点", cls: "st-paused" }
    : hasError
      ? { label: "失败", cls: "st-failed" }
      : effectiveStatus === "stale"
        ? { label: "待更新", cls: "st-stale" }
        : null;

  return (
    <div
      className={[
        "canvas-node-outer",
        selected ? "is-selected" : "",
        isBusy ? "is-busy" : "",
        showQuickAdd ? "quick-add-open" : "",
      ]
        .filter(Boolean)
        .join(" ")}
      onMouseLeave={() => setShowQuickAdd(false)}
    >
      {/* External Floating Category Pill & Status/Credit Badge OUTSIDE ABOVE the card */}
      <div className="node-float-header">
        <span className={`node-cat-pill cat-${spec.category}`}>
          {renderNodeIcon(spec.type, 12)}
          <span>{spec.label}</span>
        </span>
        <div className="node-float-right">
          {topRightStatus && (
            <span className={`node-float-status ${topRightStatus.cls}`}>
              <i className="node-status-dot" />
              <span>{topRightStatus.label}</span>
            </span>
          )}
          {quote > 0 && (
            <span className="node-credit-pill tabular-nums">
              <TripoCoin variant="yellow" size={13} />
              <span>{quote}</span>
            </span>
          )}
        </div>
      </div>

      {/* True 1:1 256x256 Gallery Card */}
      <div
        className={[
          "canvas-node-card",
          selected ? "selected" : "",
          isBusy ? "is-busy" : "",
          hasError ? "has-error" : "",
          isPausedHere ? "is-paused" : "",
        ]
          .filter(Boolean)
          .join(" ")}
      >
        {/* Input Handles (+ subtle hover port labels for multi-input nodes) */}
        {spec.inputs.map((port, idx) => {
          const topPct = ((idx + 1) / (spec.inputs.length + 1)) * 100;
          return (
            <React.Fragment key={port.id}>
              <Handle
                id={port.id}
                type="target"
                position={Position.Left}
                style={{ top: `${topPct}%` }}
                className={`port-handle port-type-${port.type}`}
                title={`${port.label}（${port.accepts
                  .map((t) => PORT_TYPE_LABELS[t] || t)
                  .join(" / ")}）`}
              />
              {spec.inputs.length > 1 && (
                <span className="port-label-tag" style={{ top: `${topPct}%` }}>
                  {shortPortLabel(port.label)}
                </span>
              )}
            </React.Fragment>
          );
        })}

        {/* Output Handle */}
        {outPort && outType && (
          <Handle
            id={outPort.id}
            type="source"
            position={Position.Right}
            style={{ top: "50%" }}
            className={`port-handle port-type-${outType}`}
            title={`${outPort.label}（${PORT_TYPE_LABELS[outType] || outType}）`}
          />
        )}

        {/* Pure Full-Bleed Visual Stage */}
        <div
          className={`node-stage ${
            thumbUrl ? (imageStage ? "is-checker-stage" : "is-studio-stage") : "is-empty-stage"
          }`}
          onDoubleClick={() => {
            if (asset && canViewInThree(asset)) {
              d.onOpenViewer(asset);
            }
          }}
        >
          {isMultiview && Object.keys(mvUrls).length > 0 ? (
            <div className="node-mv-grid">
              {VIEW_LABELS.map(([slot, label]) => (
                <div key={slot} className="node-mv-cell">
                  {mvUrls[slot] ? <img src={mvUrls[slot]} alt={label} /> : null}
                  <span className="node-mv-tag">{label}</span>
                </div>
              ))}
            </div>
          ) : thumbUrl ? (
            <img
              className={`node-preview-img ${imageStage ? "is-image-preview" : "is-model-preview"}`}
              src={thumbUrl}
              alt={spec.label}
            />
          ) : (
            <div className="node-stage-empty">
              <span className={`node-empty-icon cat-${spec.category}`}>
                {renderNodeIcon(spec.type, 22)}
              </span>
              <span className="node-empty-hint">{emptyHintForNode(spec, params)}</span>
              {spec.type === "upload" && (
                <button
                  type="button"
                  className="btn btn-xs node-empty-cta nodrag nopan"
                  onClick={(ev) => {
                    ev.stopPropagation();
                    d.onPickLocalFile(nodeId, params.media_kind === "model" ? "model" : "image");
                  }}
                >
                  <FolderOpen size={12} />
                  <span>选择文件</span>
                </button>
              )}
              {spec.type === "blender_scene" && (
                <button
                  type="button"
                  className="btn btn-xs node-empty-cta nodrag nopan"
                  onClick={(ev) => {
                    ev.stopPropagation();
                    d.onCaptureBlender(
                      nodeId,
                      params.capture_mode === "viewport" ? "viewport" : "mesh",
                    );
                  }}
                >
                  {params.capture_mode === "viewport" ? <Camera size={12} /> : <Box size={12} />}
                  <span>{params.capture_mode === "viewport" ? "截取视口" : "抓取场景"}</span>
                </button>
              )}
              {specSummary && <span className="node-spec-chip">{specSummary}</span>}
            </div>
          )}

          {/* Subtle translucent corner badge ONLY while running */}
          {isBusy && (
            <span className="node-busy-badge tabular-nums">
              <Loader2 size={11} className="spin-icon" />
              <span>
                {STATUS_LABELS[rawStatus] || "运行中"} {Math.round(progress)}%
              </span>
            </span>
          )}

          {/* Subtle face-count badge on hover for 3D models */}
          {trisCount > 0 && !isBusy && (
            <span className="node-tris-badge tabular-nums">{trisCount.toLocaleString()} 面</span>
          )}

          {/* Subtle bottom-center candidate switcher ONLY when >1 candidate */}
          {candidates.length > 1 && (
            <div className="candidate-float-row nodrag nopan" onClick={(e) => e.stopPropagation()}>
              {candidates.map((cand, idx) => (
                <button
                  key={cand.candidateId}
                  type="button"
                  className={`candidate-dot tabular-nums ${
                    nodeRun?.selectedCandidateId === cand.candidateId ? "active" : ""
                  }`}
                  disabled={cand.status !== "succeeded"}
                  onClick={() => d.onSelectCandidate(nodeId, cand.candidateId)}
                  title={
                    cand.status === "succeeded"
                      ? `切换至候选 ${idx + 1}`
                      : `候选 ${idx + 1}（${STATUS_LABELS[cand.status] || cand.status}）`
                  }
                >
                  {idx + 1}
                </button>
              ))}
            </div>
          )}

          {/* Compact frosted error overlay when node failed / invalid */}
          {hasError && errorText && (
            <div className="node-error-overlay" title={errorText}>
              <AlertCircle size={13} className="node-error-icon" />
              <span className="node-error-text">{errorText}</span>
            </div>
          )}

          {/* Glowing Tripo Yellow bottom progress bar while running */}
          {isBusy && (
            <div className="node-progress-track">
              <div className="node-progress-fill" style={{ width: `${progress}%` }} />
            </div>
          )}
        </div>
      </div>

      {/* Floating Hover / Selected Action Dock OUTSIDE BELOW the card */}
      <div className="node-hover-dock nodrag nopan" onClick={(e) => e.stopPropagation()}>
        <div className="node-hover-dock-pill">
          <button
            type="button"
            className="dock-btn dock-btn-run"
            disabled={isBusy || projectBusy}
            onClick={() => d.onRunSingle(nodeId)}
            title={projectBusy ? "当前项目已有任务运行中，请等待完成或先停止" : "运行至本节点"}
          >
            <Play size={11} fill="currentColor" />
            <span>运行</span>
          </button>

          {asset && canViewInThree(asset) && (
            <button
              type="button"
              className="dock-btn"
              onClick={() => d.onOpenViewer(asset)}
              title="全屏 3D 预览"
            >
              <Maximize2 size={11} />
              <span>3D</span>
            </button>
          )}

          {showBlenderActions && asset && (
            <>
              <button
                type="button"
                className="dock-btn"
                disabled={!importable}
                onClick={() => d.onImportToBlender(asset.id, restoreTransform)}
                title={importable ? "导入到 Blender 当前集合" : BLENDER_IMPORT_BLOCKED_TIP}
              >
                <Download size={11} />
                <span>进 Blender</span>
              </button>
              <button
                type="button"
                className="dock-btn"
                disabled={!importable}
                onClick={() => d.onBeginViewportPlace(asset.id, autoRestore)}
                title={importable ? "隐藏画布并点选放入 3D 视口" : BLENDER_IMPORT_BLOCKED_TIP}
              >
                <MousePointerClick size={11} />
                <span>放进视口</span>
              </button>
              {(spec.type === "output" || asset.kind === "export") && (
                <button
                  type="button"
                  className="dock-btn"
                  onClick={() => d.onSaveToDisk(asset.id)}
                  title="保存到本机磁盘"
                >
                  <Save size={11} />
                  <span>保存</span>
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {/* Signature right-side '+' quick-add downstream button with continuous hover bridge */}
      {outPort && compatibleNext.length > 0 && (
        <div className="quick-add-wrap nodrag nopan" onClick={(ev) => ev.stopPropagation()}>
          <button
            type="button"
            className="quick-add-btn"
            title="快速添加并连接下游节点"
            onClick={() => setShowQuickAdd((v) => !v)}
          >
            <Plus size={13} strokeWidth={2.4} />
          </button>

          {showQuickAdd && (
            <div className="quick-add-popover">
              <div className="quick-add-title">连接下一个节点</div>
              {compatibleNext.map((item) => (
                <button
                  key={`${item.type}:${item.targetPort}`}
                  type="button"
                  className="quick-add-item"
                  onClick={() => {
                    setShowQuickAdd(false);
                    d.onQuickAddNext(nodeId, outPort.id, item.type, item.targetPort);
                  }}
                >
                  <span className={`add-menu-icon cat-${item.category}`}>
                    {renderNodeIcon(item.type, 12)}
                  </span>
                  <span className="quick-add-item-copy">
                    <span className="quick-add-item-label">{item.label}</span>
                    <span className="quick-add-item-port">{shortPortLabel(item.targetPortLabel)}</span>
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
});

CanvasNodeCard.displayName = "CanvasNodeCard";
