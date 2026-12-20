/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Transient status toast stack anchored at bottom-right. */

import React from "react";
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";
import type { ToastItem } from "../types";

interface ToastStackProps {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
}

function renderToastIcon(kind: ToastItem["kind"]) {
  switch (kind) {
    case "success":
      return <CheckCircle2 size={14} className="toast-icon" />;
    case "warning":
      return <AlertTriangle size={14} className="toast-icon" />;
    case "error":
      return <XCircle size={14} className="toast-icon" />;
    default:
      return <Info size={14} className="toast-icon" />;
  }
}

export const ToastStack: React.FC<ToastStackProps> = ({ toasts, onDismiss }) => {
  if (toasts.length === 0) return null;

  return (
    <div className="toast-stack" role="status" aria-live="polite">
      {toasts.map((toast) => (
        <div key={toast.id} className={`toast-item t-${toast.kind}`}>
          {renderToastIcon(toast.kind)}
          <span className="toast-msg">{toast.message}</span>
          <button
            type="button"
            className="toast-close-btn"
            aria-label="关闭提示"
            onClick={() => onDismiss(toast.id)}
          >
            <X size={12} />
          </button>
        </div>
      ))}
    </div>
  );
};
