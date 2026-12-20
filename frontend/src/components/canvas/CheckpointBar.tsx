/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Bottom-center floating Control Mode checkpoint pause bar. */

import React from "react";
import { PauseCircle, Play, Square } from "lucide-react";

interface CheckpointBarProps {
  runId: string;
  pausedNodeLabel: string;
  onContinue: (runId: string) => void;
  onStop: (runId: string) => void;
}

export const CheckpointBar: React.FC<CheckpointBarProps> = ({
  runId,
  pausedNodeLabel,
  onContinue,
  onStop,
}) => {
  return (
    <div className="checkpoint-bar" onClick={(e) => e.stopPropagation()}>
      <PauseCircle size={15} className="checkpoint-icon" />
      <span className="checkpoint-text">
        已在「<strong>{pausedNodeLabel}</strong>」检查点暂停 — 可预览 3D、切换候选或先导入检查
      </span>
      <button
        type="button"
        className="btn btn-primary btn-xs btn-pill"
        onClick={() => onContinue(runId)}
      >
        <Play size={11} fill="currentColor" />
        <span>继续下一步</span>
      </button>
      <button
        type="button"
        className="btn btn-danger btn-xs btn-pill"
        onClick={() => onStop(runId)}
      >
        <Square size={10} fill="currentColor" />
        <span>停止后续</span>
      </button>
    </div>
  );
};
