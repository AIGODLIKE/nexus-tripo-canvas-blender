/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Bottom-left minimalist floating viewport bar with upward zoom preset popover. */

import React, { useEffect, useRef, useState } from "react";
import { ChevronDown, Eye, EyeOff, Maximize, Redo2, Undo2 } from "lucide-react";

const ZOOM_PRESETS = [50, 75, 100, 150, 200] as const;

interface ViewportBarProps {
  hideEdges: boolean;
  zoomPct: number;
  canUndo: boolean;
  canRedo: boolean;
  onToggleEdges: () => void;
  onFitView: () => void;
  onZoomToPct: (pct: number) => void;
  onUndo: () => void;
  onRedo: () => void;
}

export const ViewportBar: React.FC<ViewportBarProps> = ({
  hideEdges,
  zoomPct,
  canUndo,
  canRedo,
  onToggleEdges,
  onFitView,
  onZoomToPct,
  onUndo,
  onRedo,
}) => {
  const [zoomMenuOpen, setZoomMenuOpen] = useState(false);
  const zoomWrapRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!zoomMenuOpen) return;
    const onPointerDown = (ev: MouseEvent) => {
      if (zoomWrapRef.current && !zoomWrapRef.current.contains(ev.target as Node)) {
        setZoomMenuOpen(false);
      }
    };
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setZoomMenuOpen(false);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [zoomMenuOpen]);

  return (
    <div className="view-controls" onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        className={`vc-btn ${hideEdges ? "is-active" : ""}`}
        title={hideEdges ? "显示节点连线" : "隐藏节点连线"}
        aria-label={hideEdges ? "显示节点连线" : "隐藏节点连线"}
        onClick={onToggleEdges}
      >
        {hideEdges ? <EyeOff size={14} /> : <Eye size={14} />}
      </button>

      <button
        type="button"
        className="vc-btn"
        title="适配全图 (Ctrl+0)"
        aria-label="适配全图"
        onClick={onFitView}
      >
        <Maximize size={13} />
      </button>

      <div className="vc-zoom-wrap" ref={zoomWrapRef}>
        <button
          type="button"
          className={`vc-zoom-trigger tabular-nums ${zoomMenuOpen ? "is-open" : ""}`}
          title="切换画布缩放比例"
          onClick={() => setZoomMenuOpen((v) => !v)}
        >
          <span>{zoomPct}%</span>
          <ChevronDown size={11} />
        </button>

        {zoomMenuOpen && (
          <div className="vc-zoom-menu">
            {ZOOM_PRESETS.map((pct) => (
              <button
                key={pct}
                type="button"
                className={`vc-zoom-option tabular-nums ${Math.abs(zoomPct - pct) <= 2 ? "is-current" : ""}`}
                onClick={() => {
                  setZoomMenuOpen(false);
                  onZoomToPct(pct);
                }}
              >
                <span>{pct}%</span>
              </button>
            ))}
            <div className="vc-zoom-sep" />
            <button
              type="button"
              className="vc-zoom-option"
              onClick={() => {
                setZoomMenuOpen(false);
                onFitView();
              }}
            >
              <span>适配全图</span>
              <span className="context-menu-kbd">Ctrl+0</span>
            </button>
          </div>
        )}
      </div>

      <div className="vc-divider" aria-hidden="true" />

      <button
        type="button"
        className="vc-btn"
        title="撤销 (Ctrl+Z)"
        aria-label="撤销"
        disabled={!canUndo}
        onClick={onUndo}
      >
        <Undo2 size={13} />
      </button>

      <button
        type="button"
        className="vc-btn"
        title="重做 (Ctrl+Shift+Z)"
        aria-label="重做"
        disabled={!canRedo}
        onClick={onRedo}
      >
        <Redo2 size={13} />
      </button>
    </div>
  );
};
