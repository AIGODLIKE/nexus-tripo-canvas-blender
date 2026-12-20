/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Vertically centered obsidian-glass floating tool rail on the left edge of the canvas. */

import React from "react";
import {
  Box,
  Camera,
  FolderPlus,
  Hand,
  Map as MapIcon,
  MousePointer2,
  Plus,
  Upload,
} from "lucide-react";

interface LeftToolRailProps {
  showAddMenu: boolean;
  interactionMode: "select" | "pan";
  showMiniMap: boolean;
  onToggleAddMenu: () => void;
  onSetInteractionMode: (mode: "select" | "pan") => void;
  onPickLocalFile: () => void;
  onCaptureMesh: () => void;
  onCaptureViewport: () => void;
  onAddGroup: () => void;
  onToggleMiniMap: () => void;
}

export const LeftToolRail: React.FC<LeftToolRailProps> = ({
  showAddMenu,
  interactionMode,
  showMiniMap,
  onToggleAddMenu,
  onSetInteractionMode,
  onPickLocalFile,
  onCaptureMesh,
  onCaptureViewport,
  onAddGroup,
  onToggleMiniMap,
}) => {
  return (
    <div className="left-toolbar" onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        className={`toolbar-btn toolbar-btn-add ${showAddMenu ? "active" : ""}`}
        title="添加节点（全部 13 类节点）"
        aria-label="添加节点"
        onClick={onToggleAddMenu}
      >
        <Plus size={18} strokeWidth={2.3} />
      </button>

      <div className="toolbar-divider" aria-hidden="true" />

      <button
        type="button"
        className={`toolbar-btn ${interactionMode === "select" ? "is-selected-tool" : ""}`}
        title="选择与框选工具 (V)"
        aria-label="选择工具"
        onClick={() => onSetInteractionMode("select")}
      >
        <MousePointer2 size={15} />
      </button>
      <button
        type="button"
        className={`toolbar-btn ${interactionMode === "pan" ? "is-selected-tool" : ""}`}
        title="抓手平移画布 (H)"
        aria-label="抓手工具"
        onClick={() => onSetInteractionMode("pan")}
      >
        <Hand size={15} />
      </button>

      <div className="toolbar-divider" aria-hidden="true" />

      <button
        type="button"
        className="toolbar-btn"
        title="上传本机图片或三维模型（支持 150 MB）"
        aria-label="上传本机素材"
        onClick={onPickLocalFile}
      >
        <Upload size={15} />
      </button>
      <button
        type="button"
        className="toolbar-btn"
        title="抓取当前 Blender 选中的三维网格"
        aria-label="抓取 Blender 网格"
        onClick={onCaptureMesh}
      >
        <Box size={15} />
      </button>
      <button
        type="button"
        className="toolbar-btn"
        title="截取当前 Blender 3D 视口画面"
        aria-label="截取 3D 视口"
        onClick={onCaptureViewport}
      >
        <Camera size={15} />
      </button>
      <button
        type="button"
        className="toolbar-btn"
        title="新建阶段分组框"
        aria-label="新建阶段分组"
        onClick={onAddGroup}
      >
        <FolderPlus size={15} />
      </button>

      <div className="toolbar-divider" aria-hidden="true" />

      <button
        type="button"
        className={`toolbar-btn ${showMiniMap ? "is-selected-tool" : ""}`}
        title={showMiniMap ? "隐藏小地图" : "显示小地图"}
        aria-label="切换小地图"
        onClick={onToggleMiniMap}
      >
        <MapIcon size={15} />
      </button>
    </div>
  );
};
