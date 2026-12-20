/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Settings, Auto-Mode Cost Confirmation, and Workflow JSON Import modal dialogs. */

import React, { useEffect, useState } from "react";
import { Eye, EyeOff, KeyRound, RefreshCw, Trash2, Upload, X, Zap } from "lucide-react";
import { formatBytes } from "../bridge";
import { TripoCoin } from "./TripoCoin";
import type { ConnectionSnapshot, RunWorkflowResponse, StorageStats } from "../types";

function useEscapeClose(onClose: () => void): void {
  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);
}

interface SettingsModalProps {
  connection: ConnectionSnapshot;
  storageStats: StorageStats;
  onClose: () => void;
  onSaveKey: (region: "global" | "cn", secret: string) => Promise<void>;
  onForgetKey: () => Promise<void>;
  onRefreshBalance: () => Promise<void>;
  onCleanupStorage: () => Promise<void>;
}

export const SettingsModal: React.FC<SettingsModalProps> = ({
  connection,
  storageStats,
  onClose,
  onSaveKey,
  onForgetKey,
  onRefreshBalance,
  onCleanupStorage,
}) => {
  const [region, setRegion] = useState<"global" | "cn">(connection.region || "global");
  const [secret, setSecret] = useState("");
  const [showSecret, setShowSecret] = useState(false);
  const [busy, setBusy] = useState(false);

  useEscapeClose(onClose);

  const handleSave = async () => {
    if (!secret.trim()) return;
    setBusy(true);
    try {
      await onSaveKey(region, secret.trim());
      setSecret("");
    } finally {
      setBusy(false);
    }
  };

  const unusedPct =
    storageStats.totalBytes > 0
      ? Math.min(100, Math.round((storageStats.unusedCandidateBytes / storageStats.totalBytes) * 100))
      : 0;

  return (
    <div className="modal-backdrop" data-nexus-no-drag onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3 className="modal-title">
            <span className="modal-icon-badge">
              <KeyRound size={14} />
            </span>
            <span>Tripo 连接与本机存储管理</span>
          </h3>
          <button
            type="button"
            className="btn btn-xs btn-icon"
            aria-label="关闭设置窗口"
            onClick={onClose}
          >
            <X size={14} />
          </button>
        </div>

        {/* Dedicated balance & online status hero card */}
        <div className="settings-hero-card">
          <div className="settings-hero-top">
            <div className="settings-status-line">
              <span
                className={`status-dot ${
                  !connection.online ? "offline" : connection.connected ? "online" : ""
                }`}
              />
              <strong>
                {!connection.online
                  ? "Blender 离线模式"
                  : connection.connected
                    ? `已连接 · ${connection.region === "cn" ? "中国大陆站" : "国际站"}`
                    : "未配置 API 密钥"}
              </strong>
              {connection.connected && (
                <span className="settings-source-chip">
                  {connection.source === "keychain" ? "系统凭据库" : "环境变量"}
                </span>
              )}
            </div>
            <button
              type="button"
              className="btn btn-xs"
              disabled={busy || !connection.connected || !connection.online}
              onClick={async () => {
                setBusy(true);
                try {
                  await onRefreshBalance();
                } finally {
                  setBusy(false);
                }
              }}
            >
              <RefreshCw size={11} />
              <span>刷新余额</span>
            </button>
          </div>

          <div className="settings-balance-row tabular-nums">
            <TripoCoin variant="yellow" size={20} />
            <span className="settings-balance-num">
              {connection.balance !== null ? connection.balance.toFixed(2) : "--"}
            </span>
            <span className="settings-balance-unit">可用积分</span>
            {connection.frozen ? (
              <span className="settings-frozen-tag">
                冻结 {connection.frozen.toFixed(2)}
              </span>
            ) : null}
          </div>

          {connection.error && <div className="modal-info-err">{connection.error}</div>}
        </div>

        <div className="field-group">
          <label className="field-label">站点区域</label>
          <div className="segmented modal-segmented">
            <button
              type="button"
              className={`segmented-btn ${region === "global" ? "active" : ""}`}
              onClick={() => setRegion("global")}
            >
              国际站 (tripo3d.ai)
            </button>
            <button
              type="button"
              className={`segmented-btn ${region === "cn" ? "active" : ""}`}
              onClick={() => setRegion("cn")}
            >
              中国大陆站 (tripo3d.com)
            </button>
          </div>
        </div>

        <div className="field-group">
          <label className="field-label">Tripo OpenAPI v3 密钥（安全存入系统凭据库）</label>
          <div className="secret-input-wrap">
            <input
              type={showSecret ? "text" : "password"}
              className="field-input secret-input"
              placeholder="输入 tsk_... 密钥（留空则保留现有连接）"
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
            />
            <button
              type="button"
              className="secret-toggle-btn"
              title={showSecret ? "隐藏密钥" : "显示密钥"}
              aria-label={showSecret ? "隐藏密钥" : "显示密钥"}
              onClick={() => setShowSecret((v) => !v)}
            >
              {showSecret ? <EyeOff size={14} /> : <Eye size={14} />}
            </button>
          </div>
          <span className="modal-field-hint">
            OpenAPI 积分与 Tripo Studio 网页会员积分相互独立；密钥仅向官方 HTTPS 接口发送。
          </span>
        </div>

        <div className="modal-btn-row">
          <button
            type="button"
            className="btn btn-primary btn-pill"
            disabled={busy || !secret.trim()}
            onClick={handleSave}
          >
            保存并验证密钥
          </button>
          {connection.connected && connection.source === "keychain" && (
            <button
              type="button"
              className="btn btn-danger btn-pill"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await onForgetKey();
                } finally {
                  setBusy(false);
                }
              }}
            >
              移除本地密钥
            </button>
          )}
        </div>

        {/* Storage stats & cleanup with visual bar */}
        <div className="inspector-section">
          <div className="inspector-section-title">本机资产缓存占用</div>
          <div className="storage-meter-card">
            <div className="storage-meter-head tabular-nums">
              <span>总计 {formatBytes(storageStats.totalBytes)}</span>
              <span className="storage-meter-sub">{storageStats.assetCount} 个本地文件</span>
            </div>
            <div className="storage-bar-track" aria-hidden="true">
              <div
                className="storage-bar-used"
                style={{ width: `${storageStats.totalBytes > 0 ? 100 - unusedPct : 0}%` }}
              />
              <div className="storage-bar-reclaim" style={{ width: `${unusedPct}%` }} />
            </div>
            <div className="storage-meter-legend tabular-nums">
              <span>
                <i className="legend-dot is-used" />
                画布有效产物
              </span>
              <span>
                <i className="legend-dot is-reclaim" />
                可清理未选候选：{formatBytes(storageStats.unusedCandidateBytes)}（
                {storageStats.unusedCandidateCount} 项）
              </span>
            </div>
          </div>

          <button
            type="button"
            className="btn"
            disabled={busy || storageStats.unusedCandidateCount === 0}
            onClick={async () => {
              setBusy(true);
              try {
                await onCleanupStorage();
              } finally {
                setBusy(false);
              }
            }}
          >
            <Trash2 size={13} />
            <span>清理未选候选缓存（不删当前画布有效产物）</span>
          </button>
        </div>

        <div className="modal-footer">
          <button type="button" className="btn btn-pill" onClick={onClose}>
            完成
          </button>
        </div>
      </div>
    </div>
  );
};

interface AutoConfirmModalProps {
  quoteInfo: RunWorkflowResponse;
  nodeLabels: Record<string, string>;
  onCancel: () => void;
  onConfirm: () => void;
}

export const AutoConfirmModal: React.FC<AutoConfirmModalProps> = ({
  quoteInfo,
  nodeLabels,
  onCancel,
  onConfirm,
}) => {
  useEscapeClose(onCancel);

  const entries = Object.entries(quoteInfo.nodeQuotes || {}).filter(([, cost]) => cost > 0);
  const projectedRemaining =
    quoteInfo.balance !== null ? quoteInfo.balance - quoteInfo.estimatedCredits : null;

  return (
    <div className="modal-backdrop" data-nexus-no-drag onClick={onCancel}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3 className="modal-title">
            <span className="modal-icon-badge">
              <Zap size={14} fill="currentColor" />
            </span>
            <span>确认自动模式积分消耗</span>
          </h3>
          <button
            type="button"
            className="btn btn-xs btn-icon"
            aria-label="取消运行"
            onClick={onCancel}
          >
            <X size={14} />
          </button>
        </div>

        <div className="info-box warn">
          本次自动模式预估总消耗 <strong className="tabular-nums">{quoteInfo.estimatedCredits} 积分</strong>
          ，超过提醒阈值（{quoteInfo.creditThreshold ?? 100} 积分）。请核对以下逐节点费用明细：
        </div>

        <div className="quote-list tabular-nums">
          {entries.map(([nid, cost]) => (
            <div key={nid} className="quote-row">
              <span>{nodeLabels[nid] || "工作流节点"}</span>
              <span className="quote-cost">
                <TripoCoin variant="yellow" size={13} />
                <strong>{cost}</strong>
              </span>
            </div>
          ))}
        </div>

        <div className="quote-summary-box tabular-nums">
          <div className="quote-row">
            <span className="quote-balance-label">当前账户可用余额</span>
            <strong>
              {quoteInfo.balance !== null ? `${quoteInfo.balance.toFixed(2)} 积分` : "未知"}
            </strong>
          </div>
          {projectedRemaining !== null && (
            <div className="quote-row">
              <span className="quote-balance-label">扣费后预计结余</span>
              <strong className={projectedRemaining < 0 ? "is-negative" : "is-positive"}>
                {projectedRemaining.toFixed(2)} 积分
              </strong>
            </div>
          )}
        </div>

        <div className="modal-footer">
          <button type="button" className="btn btn-pill" onClick={onCancel}>
            取消
          </button>
          <button type="button" className="btn btn-primary btn-pill" onClick={onConfirm}>
            <span>确认并运行</span>
            <span className="run-credit-badge tabular-nums">
              <TripoCoin variant="dark" size={13} />
              <span>{quoteInfo.estimatedCredits}</span>
            </span>
          </button>
        </div>
      </div>
    </div>
  );
};

interface ImportWorkflowModalProps {
  onClose: () => void;
  onImport: (jsonText: string) => Promise<void>;
}

export const ImportWorkflowModal: React.FC<ImportWorkflowModalProps> = ({ onClose, onImport }) => {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEscapeClose(onClose);

  const handleFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setError(null);
    const content = await file.text();
    setText(content);
  };

  return (
    <div className="modal-backdrop" data-nexus-no-drag onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3 className="modal-title">导入工作流模板</h3>
          <button
            type="button"
            className="btn btn-xs btn-icon"
            aria-label="关闭导入窗口"
            onClick={onClose}
          >
            <X size={14} />
          </button>
        </div>

        <label className="btn btn-pill modal-file-btn">
          <Upload size={13} />
          <span>选择本地模板文件 (.json)</span>
          <input
            type="file"
            accept=".json,application/json"
            className="sr-file-input"
            onChange={handleFile}
          />
        </label>

        <textarea
          className="field-textarea modal-json-textarea"
          placeholder='粘贴导出的工作流模板内容，例如 {"schema_version":"1.0", ...}'
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            if (error) setError(null);
          }}
        />

        {error && <div className="info-box error">{error}</div>}

        <div className="modal-footer">
          <button type="button" className="btn btn-pill" onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="btn btn-primary btn-pill"
            disabled={busy || !text.trim()}
            onClick={async () => {
              setBusy(true);
              setError(null);
              try {
                await onImport(text);
                onClose();
              } catch (err) {
                setError(err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(false);
              }
            }}
          >
            校验并导入为新项目
          </button>
        </div>
      </div>
    </div>
  );
};
