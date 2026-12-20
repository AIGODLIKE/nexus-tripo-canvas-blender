/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Right-click context menu for canvas pane, nodes, and edges. */

import React from "react";
import {
  Box,
  Camera,
  Copy,
  Eye,
  EyeOff,
  FolderPlus,
  Maximize,
  Maximize2,
  Play,
  Plus,
  SlidersHorizontal,
  Trash2,
  Upload,
} from "lucide-react";

export type CanvasContextMenuState =
  | { kind: "pane"; clientX: number; clientY: number; flowX: number; flowY: number }
  | {
      kind: "node";
      clientX: number;
      clientY: number;
      nodeId: string;
      nodeLabel: string;
      canPreview3D: boolean;
    }
  | { kind: "edge"; clientX: number; clientY: number; edgeId: string };

interface CanvasContextMenuProps {
  menu: CanvasContextMenuState;
  hideEdges: boolean;
  projectBusy: boolean;
  onClose: () => void;
  onOpenAddPaletteAt: (clientX: number, clientY: number, flowX: number, flowY: number) => void;
  onAddGroupAt: (flowX: number, flowY: number) => void;
  onPickLocalFile: () => void;
  onCaptureMesh: () => void;
  onCaptureViewport: () => void;
  onToggleEdges: () => void;
  onFitView: () => void;
  onRunNode: (nodeId: string) => void;
  onPreviewNode3D: (nodeId: string) => void;
  onInspectNode: (nodeId: string) => void;
  onDuplicateNode: (nodeId: string) => void;
  onDeleteNode: (nodeId: string) => void;
  onDeleteEdge: (edgeId: string) => void;
}

export const CanvasContextMenu: React.FC<CanvasContextMenuProps> = ({
  menu,
  hideEdges,
  projectBusy,
  onClose,
  onOpenAddPaletteAt,
  onAddGroupAt,
  onPickLocalFile,
  onCaptureMesh,
  onCaptureViewport,
  onToggleEdges,
  onFitView,
  onRunNode,
  onPreviewNode3D,
  onInspectNode,
  onDuplicateNode,
  onDeleteNode,
  onDeleteEdge,
}) => {
  const menuW = 208;
  const menuH = menu.kind === "pane" ? 268 : menu.kind === "node" ? 210 : 56;
  const left = Math.min(menu.clientX, Math.max(8, window.innerWidth - menuW - 12));
  const top = Math.min(menu.clientY, Math.max(56, window.innerHeight - menuH - 12));

  return (
    <div
      className="canvas-context-menu"
      style={{ left, top }}
      onClick={(e) => e.stopPropagation()}
      onContextMenu={(e) => e.preventDefault()}
    >
      {menu.kind === "node" ? (
        <>
          <div className="context-menu-header">{menu.nodeLabel}</div>
          <button
            type="button"
            className="context-menu-item"
            disabled={projectBusy}
            onClick={() => {
              onClose();
              onRunNode(menu.nodeId);
            }}
          >
            <Play size={13} />
            <span>运行至此节点</span>
          </button>
          {menu.canPreview3D && (
            <button
              type="button"
              className="context-menu-item"
              onClick={() => {
                onClose();
                onPreviewNode3D(menu.nodeId);
              }}
            >
              <Maximize2 size={13} />
              <span>全屏 3D 预览</span>
            </button>
          )}
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onClose();
              onDuplicateNode(menu.nodeId);
            }}
          >
            <Copy size={13} />
            <span>复制节点</span>
          </button>
          <div className="context-menu-divider" />
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onClose();
              onInspectNode(menu.nodeId);
            }}
          >
            <SlidersHorizontal size={13} />
            <span>查看/编辑参数</span>
          </button>
          <button
            type="button"
            className="context-menu-item is-danger"
            onClick={() => {
              onClose();
              onDeleteNode(menu.nodeId);
            }}
          >
            <Trash2 size={13} />
            <span>删除节点</span>
            <span className="context-menu-kbd">Delete</span>
          </button>
        </>
      ) : menu.kind === "edge" ? (
        <button
          type="button"
          className="context-menu-item is-danger"
          onClick={() => {
            onClose();
            onDeleteEdge(menu.edgeId);
          }}
        >
          <Trash2 size={13} />
          <span>删除连线</span>
          <span className="context-menu-kbd">Delete</span>
        </button>
      ) : (
        <>
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onClose();
              onOpenAddPaletteAt(menu.clientX, menu.clientY, menu.flowX, menu.flowY);
            }}
          >
            <Plus size={13} />
            <span>在此添加节点…</span>
          </button>
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onClose();
              onAddGroupAt(menu.flowX, menu.flowY);
            }}
          >
            <FolderPlus size={13} />
            <span>新建阶段分组</span>
          </button>
          <div className="context-menu-divider" />
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onClose();
              onPickLocalFile();
            }}
          >
            <Upload size={13} />
            <span>上传本机素材</span>
          </button>
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onClose();
              onCaptureMesh();
            }}
          >
            <Box size={13} />
            <span>抓取 Blender 网格</span>
          </button>
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onClose();
              onCaptureViewport();
            }}
          >
            <Camera size={13} />
            <span>截取 3D 视口</span>
          </button>
          <div className="context-menu-divider" />
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onClose();
              onFitView();
            }}
          >
            <Maximize size={13} />
            <span>适配全图</span>
            <span className="context-menu-kbd">Ctrl+0</span>
          </button>
          <button
            type="button"
            className="context-menu-item"
            onClick={() => {
              onClose();
              onToggleEdges();
            }}
          >
            {hideEdges ? <Eye size={13} /> : <EyeOff size={13} />}
            <span>{hideEdges ? "显示连线" : "隐藏连线"}</span>
          </button>
        </>
      )}
    </div>
  );
};
