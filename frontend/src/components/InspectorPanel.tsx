/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Floating obsidian-glass right Inspector panel composing field controls, actions & sticky CTA. */

import React, { useState } from "react";
import {
  Box,
  Camera,
  ChevronRight,
  Download,
  FolderOpen,
  MousePointerClick,
  Play,
  RefreshCw,
  Save,
  Trash2,
  X,
} from "lucide-react";
import { TripoCoin } from "./TripoCoin";
import { InspectorField } from "./inspector/InspectorField";
import { ADVANCED_FIELD_KEYS, MULTIVIEW_VIEWS, shouldShowField } from "./inspector/fieldRules";
import { BLENDER_IMPORT_BLOCKED_TIP, isBlenderImportable } from "../utils/assets";
import { renderNodeIcon } from "../utils/nodeIcons";
import type {
  AssetRecord,
  GraphEdge,
  GraphNode,
  NodeRunRecord,
  NodeSpec,
  ValidationIssue,
} from "../types";

interface InspectorPanelProps {
  node: GraphNode;
  spec: NodeSpec;
  edges: GraphEdge[];
  nodeRun?: NodeRunRecord;
  asset?: AssetRecord;
  upstreamAsset?: AssetRecord;
  quote: number;
  projectBusy: boolean;
  errors: ValidationIssue[];
  warnings: ValidationIssue[];
  onClose: () => void;
  onChangeParams: (nodeId: string, patch: Record<string, unknown>, coalesceKey?: string) => void;
  onDeleteNode: (nodeId: string) => void;
  onRunSingle: (nodeId: string) => void;
  onPickLocalFile: (nodeId: string, mediaKind: "image" | "model") => void;
  onCaptureBlender: (nodeId: string, mode: "mesh" | "viewport") => void;
  onEditMultiview: (nodeId: string, view: string, prompt: string) => void;
  onImportToBlender: (assetId: string, restoreTransform: boolean) => void;
  onBeginViewportPlace: (assetId: string, autoRestore: boolean) => void;
  onConvertAndExport: (nodeId: string, assetId: string, params: Record<string, unknown>) => void;
  onSaveToDisk: (assetId: string) => void;
}

export const InspectorPanel: React.FC<InspectorPanelProps> = ({
  node,
  spec,
  edges,
  nodeRun,
  asset,
  upstreamAsset,
  quote,
  projectBusy,
  errors,
  warnings,
  onClose,
  onChangeParams,
  onDeleteNode,
  onRunSingle,
  onPickLocalFile,
  onCaptureBlender,
  onEditMultiview,
  onImportToBlender,
  onBeginViewportPlace,
  onConvertAndExport,
  onSaveToDisk,
}) => {
  const [editView, setEditView] = useState("front");
  const [editPrompt, setEditPrompt] = useState("");

  const params = node.params || {};
  const incoming = edges.filter((e) => e.dstNode === node.id);
  const hasImageInput = incoming.some((e) => e.dstPort === "image");
  const hasMultiviewInput = incoming.some((e) => e.dstPort === "multiview");

  const effectiveAsset = asset || upstreamAsset;
  const hasNormalize = Boolean(nodeRun?.normalizeMeta || effectiveAsset?.normalizeMeta);
  const availableParts = upstreamAsset?.partNames?.length
    ? upstreamAsset.partNames
    : asset?.partNames || [];
  const effectiveImportable = isBlenderImportable(effectiveAsset);

  const advancedSet = ADVANCED_FIELD_KEYS[spec.type];
  const visibleFields = spec.fields.filter((f) =>
    shouldShowField(spec, f, params, hasImageInput, hasMultiviewInput),
  );
  const primaryFields = advancedSet
    ? visibleFields.filter((f) => !advancedSet.has(f.key))
    : visibleFields;
  const advancedFields = advancedSet
    ? visibleFields.filter((f) => advancedSet.has(f.key))
    : [];

  const appendPartName = (part: string) => {
    const current = String(params.part_names || "")
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!current.includes(part)) {
      current.push(part);
      onChangeParams(node.id, { part_names: current.join(", ") });
    }
  };

  return (
    <aside className="inspector-drawer" onClick={(e) => e.stopPropagation()}>
      <div className="inspector-header">
        <div className="inspector-head-info">
          <span className={`inspector-head-badge cat-${spec.category}`}>
            {renderNodeIcon(spec.type, 14)}
          </span>
          <div className="inspector-head-text">
            <div className="inspector-title">{spec.label}</div>
            <div className="inspector-meta tabular-nums">
              <span className="inspector-quote">
                <TripoCoin variant="yellow" size={12} />
                <span>预估 {quote}</span>
              </span>
              {nodeRun && nodeRun.actualCredits > 0 ? (
                <span>· 实耗 {nodeRun.actualCredits}</span>
              ) : null}
            </div>
          </div>
        </div>

        <div className="inspector-head-actions">
          <button
            type="button"
            className="btn btn-xs btn-icon"
            onClick={() => onDeleteNode(node.id)}
            title="删除该节点 (Delete)"
            aria-label="删除节点"
          >
            <Trash2 size={12} />
          </button>
          <button
            type="button"
            className="btn btn-xs btn-icon"
            onClick={onClose}
            title="收起属性面板"
            aria-label="收起属性面板"
          >
            <X size={13} />
          </button>
        </div>
      </div>

      <div className="inspector-body">
        <div className="inspector-desc">{spec.description}</div>

        {/* Node-specific quick input controls */}
        {spec.type === "upload" && (
          <div className="inspector-action-row">
            <button
              type="button"
              className="btn inspector-btn-full"
              onClick={() =>
                onPickLocalFile(node.id, params.media_kind === "model" ? "model" : "image")
              }
            >
              <FolderOpen size={13} />
              <span>Blender 原生文件选择（支持 150 MB）</span>
            </button>
          </div>
        )}

        {spec.type === "blender_scene" && (
          <div className="inspector-action-row">
            <button
              type="button"
              className="btn inspector-btn-full"
              onClick={() => onCaptureBlender(node.id, "mesh")}
            >
              <Box size={13} />
              <span>抓取选中网格</span>
            </button>
            <button
              type="button"
              className="btn inspector-btn-full"
              onClick={() => onCaptureBlender(node.id, "viewport")}
            >
              <Camera size={13} />
              <span>截取 3D 视口</span>
            </button>
          </div>
        )}

        {/* Primary Parameter Fields */}
        {primaryFields.map((field) => (
          <InspectorField
            key={field.key}
            nodeId={node.id}
            spec={spec}
            field={field}
            params={params}
            hasImageInput={hasImageInput}
            onChangeParams={onChangeParams}
          />
        ))}

        {/* Low-frequency Advanced Parameters Disclosure */}
        {advancedFields.length > 0 && (
          <details className="inspector-advanced">
            <summary className="inspector-advanced-summary">
              <ChevronRight size={13} className="advanced-chevron" />
              <span>高级参数</span>
              <span className="advanced-count">{advancedFields.length} 项</span>
            </summary>
            <div className="inspector-advanced-body">
              {advancedFields.map((field) => (
                <InspectorField
                  key={field.key}
                  nodeId={node.id}
                  spec={spec}
                  field={field}
                  params={params}
                  hasImageInput={hasImageInput}
                  onChangeParams={onChangeParams}
                />
              ))}
            </div>
          </details>
        )}

        {/* Clickable part names helper for complete / retopo / texture */}
        {["complete", "retopo", "texture"].includes(spec.type) && availableParts.length > 0 && (
          <div className="field-group">
            <span className="field-label">点击快捷填入已识别部件：</span>
            <div className="part-chips">
              {availableParts.map((part) => (
                <button
                  key={part}
                  type="button"
                  className="part-chip"
                  onClick={() => appendPartName(part)}
                >
                  + {part}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Inline Multiview Editor with pure Chinese 4-chip selector */}
        {spec.type === "multiview" && nodeRun?.status === "succeeded" && (
          <div className="inspector-section">
            <div className="inspector-section-title">单视角微调（5 积分）</div>
            <div className="inspector-chip-group">
              {MULTIVIEW_VIEWS.map(([val, lbl]) => (
                <button
                  key={val}
                  type="button"
                  className={`inspector-chip-btn ${editView === val ? "active" : ""}`}
                  onClick={() => setEditView(val)}
                >
                  {lbl}
                </button>
              ))}
            </div>
            <textarea
              className="field-textarea field-textarea-compact"
              placeholder="输入该视角的局部修改说明，例如：把披风颜色改为深蓝色"
              value={editPrompt}
              onChange={(e) => setEditPrompt(e.target.value)}
            />
            <button
              type="button"
              className="btn inspector-btn-full"
              disabled={projectBusy || !editPrompt.trim()}
              onClick={() => {
                onEditMultiview(node.id, editView, editPrompt.trim());
                setEditPrompt("");
              }}
            >
              <RefreshCw size={12} />
              <span>微调所选视角</span>
            </button>
          </div>
        )}

        {/* Output Node Direct Delivery Actions */}
        {spec.type === "output" && (
          <div className="inspector-section">
            <div className="inspector-section-title">Blender 场景交付与导出</div>
            {hasNormalize && (
              <div className="info-box neutral">
                已检测到源模型归一化坐标，开启「原位回填」可将结果精确还原到原 Blender 物体的位置与比例。
              </div>
            )}
            <div className="inspector-action-col">
              {effectiveAsset ? (
                <>
                  <button
                    type="button"
                    className="btn btn-success inspector-btn-full"
                    disabled={!effectiveImportable}
                    title={
                      effectiveImportable
                        ? "导入到 Blender 当前集合"
                        : BLENDER_IMPORT_BLOCKED_TIP
                    }
                    onClick={() =>
                      onImportToBlender(effectiveAsset.id, Boolean(params.restore_transform))
                    }
                  >
                    <Download size={13} />
                    <span>
                      {params.restore_transform && hasNormalize
                        ? "导入 Blender（原位还原坐标）"
                        : "一键导入 Blender 当前集合"}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="btn inspector-btn-full"
                    disabled={!effectiveImportable}
                    title={
                      effectiveImportable
                        ? "隐藏画布并点选放入 3D 视口"
                        : BLENDER_IMPORT_BLOCKED_TIP
                    }
                    onClick={() =>
                      onBeginViewportPlace(effectiveAsset.id, Boolean(params.auto_restore))
                    }
                  >
                    <MousePointerClick size={13} />
                    <span>点选放进 3D 视口</span>
                  </button>
                  <button
                    type="button"
                    className="btn inspector-btn-full"
                    onClick={() => onSaveToDisk(effectiveAsset.id)}
                  >
                    <Save size={13} />
                    <span>保存到本机</span>
                  </button>
                  {params.output_mode === "convert_export" && (
                    <button
                      type="button"
                      className="btn inspector-btn-full"
                      disabled={projectBusy || !upstreamAsset}
                      title={
                        projectBusy
                          ? "当前项目已有任务运行中"
                          : !upstreamAsset
                            ? "请先运行上游模型节点后再执行格式转换"
                            : "转换上游三维模型并导出"
                      }
                      onClick={() => {
                        if (upstreamAsset) {
                          onConvertAndExport(node.id, upstreamAsset.id, params);
                        }
                      }}
                    >
                      立即执行云端格式转换（10 积分）
                    </button>
                  )}
                </>
              ) : (
                <div className="info-box neutral">请先运行上游节点产出模型或图片后再交付。</div>
              )}
            </div>
          </div>
        )}

        {/* Errors & Warnings */}
        {(errors.length > 0 || nodeRun?.error) && (
          <div className="info-box error">
            {nodeRun?.error || errors.map((e) => e.message).join("；")}
          </div>
        )}

        {warnings.length > 0 && (
          <div className="info-box warn">
            {warnings.map((w, idx) => (
              <div key={idx}>{w.message}</div>
            ))}
          </div>
        )}

        {/* Run Metadata */}
        {(nodeRun?.taskId || asset) && (
          <div className="inspector-section">
            <div className="inspector-section-title">运行与资产详情</div>
            <div className="info-box neutral inspector-meta-box tabular-nums">
              {asset && (
                <div>
                  当前资产：{asset.name}
                  {asset.equivalentTriangles > 0
                    ? `（${asset.equivalentTriangles.toLocaleString()} 等效三角面）`
                    : ""}
                </div>
              )}
              {nodeRun?.taskId && (
                <div className="inspector-task-id">任务编号：{nodeRun.taskId}</div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Sticky Bottom Full-Width Tripo Yellow CTA */}
      <div className="inspector-footer">
        <button
          type="button"
          className="btn btn-primary btn-pill inspector-run-cta"
          disabled={projectBusy}
          onClick={() => onRunSingle(node.id)}
          title={projectBusy ? "当前项目已有任务运行中，请等待完成或先停止" : "运行至此节点"}
        >
          <Play size={12} fill="currentColor" />
          <span>运行此节点</span>
          {quote > 0 && (
            <span className="run-credit-badge tabular-nums">
              <TripoCoin variant="dark" size={14} />
              <span>{quote}</span>
            </span>
          )}
        </button>
      </div>
    </aside>
  );
};
