/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Centered onboarding guide card shown only when a canvas has zero nodes. */

import React from "react";
import { Box, Plus, Upload } from "lucide-react";

interface EmptyCanvasGuideProps {
  onOpenAddMenu: () => void;
  onPickLocalFile: () => void;
  onCaptureMesh: () => void;
}

export const EmptyCanvasGuide: React.FC<EmptyCanvasGuideProps> = ({
  onOpenAddMenu,
  onPickLocalFile,
  onCaptureMesh,
}) => {
  return (
    <div className="empty-canvas-guide" onClick={(e) => e.stopPropagation()}>
      <div className="empty-guide-mark" aria-hidden="true">
        <svg viewBox="0 0 28 28" width="24" height="24" fill="none">
          <path
            d="M6 19.5L11.5 9.5L16.5 16.5L22 8.5"
            stroke="#f9cf00"
            strokeWidth="2.1"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <circle cx="6" cy="19.5" r="2.3" fill="#f9cf00" />
          <circle cx="11.5" cy="9.5" r="2.3" fill="#f5f5f7" />
          <circle cx="22" cy="8.5" r="2.3" fill="#f9cf00" />
        </svg>
      </div>
      <div className="empty-guide-title">从这里开始搭建 3D 工作流</div>
      <div className="empty-guide-sub">
        拖入图片/模型、按 <kbd className="kbd-chip">Ctrl+V</kbd> 粘贴截图，或双击画布空白处添加节点
      </div>
      <div className="empty-guide-actions">
        <button type="button" className="btn btn-primary btn-pill" onClick={onOpenAddMenu}>
          <Plus size={13} strokeWidth={2.5} />
          <span>添加第一个节点</span>
        </button>
        <button type="button" className="btn btn-pill" onClick={onPickLocalFile}>
          <Upload size={13} />
          <span>上传本地素材</span>
        </button>
        <button type="button" className="btn btn-pill" onClick={onCaptureMesh}>
          <Box size={13} />
          <span>抓取 Blender 选中模型</span>
        </button>
      </div>
    </div>
  );
};
