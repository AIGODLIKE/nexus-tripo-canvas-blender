/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Custom smooth Bezier edge with Tripo-yellow selection glow and animated running energy. */

import React from "react";
import { BaseEdge, getBezierPath, type EdgeProps } from "@xyflow/react";

export interface CanvasEdgeData extends Record<string, unknown> {
  isRunning?: boolean;
  isStale?: boolean;
}

export const CanvasEdge: React.FC<EdgeProps> = React.memo(
  ({
    id,
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
    selected,
    data,
  }) => {
    const edgeData = data as CanvasEdgeData | undefined;
    const isRunning = Boolean(edgeData?.isRunning);
    const isStale = Boolean(edgeData?.isStale);

    const [edgePath] = getBezierPath({
      sourceX,
      sourceY,
      sourcePosition,
      targetX,
      targetY,
      targetPosition,
      curvature: 0.42,
    });

    const stateClass = selected
      ? "is-selected"
      : isRunning
        ? "is-running"
        : isStale
          ? "is-stale"
          : "";

    return (
      <g className={`canvas-edge-group ${stateClass}`}>
        {(selected || isRunning) && (
          <path className="canvas-edge-glow" d={edgePath} fill="none" />
        )}
        <BaseEdge id={id} path={edgePath} className="canvas-edge-base" />
        {isRunning && (
          <path className="canvas-edge-pulse" d={edgePath} fill="none" />
        )}
      </g>
    );
  },
);

CanvasEdge.displayName = "CanvasEdge";
