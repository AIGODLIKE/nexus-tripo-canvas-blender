/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Window topbar rendered via portals into static host header slots. */

import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ArrowLeft,
  ChevronDown,
  Download,
  FolderOpen,
  Home,
  KeyRound,
  Pencil,
  Play,
  Plus,
  Settings,
  Square,
} from "lucide-react";
import { TripoCoin } from "./TripoCoin";
import type {
  ConnectionSnapshot,
  ProjectRecord,
  ProjectSummary,
  RunMode,
  RunRecord,
} from "../types";

interface TopBarProps {
  activeProject: ProjectRecord | null;
  projects: ProjectSummary[];
  connection: ConnectionSnapshot;
  latestRun: RunRecord | null;
  pendingCredits: number;
  runningStageText: string;
  onExitProject: () => void;
  onOpenProject: (projectId: string) => void;
  onCreateBlank: () => void;
  onRenameProject: (projectId: string, nextName: string) => void;
  onExportWorkflowJson: () => void;
  onChangeRunMode: (mode: RunMode) => void;
  onRunWorkflow: () => void;
  onContinueRun: (runId: string) => void;
  onStopRun: (runId: string) => void;
  onOpenSettings: () => void;
}

export const TopBar: React.FC<TopBarProps> = ({
  activeProject,
  projects,
  connection,
  latestRun,
  pendingCredits,
  runningStageText,
  onExitProject,
  onOpenProject,
  onCreateBlank,
  onRenameProject,
  onExportWorkflowJson,
  onChangeRunMode,
  onRunWorkflow,
  onContinueRun,
  onStopRun,
  onOpenSettings,
}) => {
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const switcherRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setEditingTitle(false);
    setMenuOpen(false);
  }, [activeProject?.id]);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (ev: MouseEvent) => {
      if (switcherRef.current && !switcherRef.current.contains(ev.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  const leftSlot = typeof document !== "undefined" ? document.getElementById("topbar-left") : null;
  const centerSlot = typeof document !== "undefined" ? document.getElementById("topbar-center") : null;
  const rightSlot = typeof document !== "undefined" ? document.getElementById("topbar-right") : null;

  const isRunning = latestRun?.status === "running" || latestRun?.status === "stopping";
  const isPaused = latestRun?.status === "paused";

  const commitTitle = () => {
    setEditingTitle(false);
    const trimmed = titleDraft.trim();
    if (activeProject && trimmed && trimmed !== activeProject.name) {
      onRenameProject(activeProject.id, trimmed);
    }
  };

  const recentOthers = activeProject
    ? projects.filter((p) => p.id !== activeProject.id).slice(0, 6)
    : [];

  return (
    <>
      {leftSlot &&
        createPortal(
          activeProject ? (
            <div className="topbar-capsule-row">
              <button
                type="button"
                className="topbar-circle-btn"
                data-nexus-no-drag
                title="返回项目画廊"
                aria-label="返回项目画廊"
                onClick={onExitProject}
              >
                <ArrowLeft size={14} />
              </button>

              <div className="project-switcher" ref={switcherRef} data-nexus-no-drag>
                {editingTitle ? (
                  <input
                    className="project-title-input"
                    data-nexus-no-drag
                    value={titleDraft}
                    autoFocus
                    onChange={(e) => setTitleDraft(e.target.value)}
                    onBlur={commitTitle}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") commitTitle();
                      if (e.key === "Escape") setEditingTitle(false);
                    }}
                  />
                ) : (
                  <button
                    type="button"
                    className={`project-switcher-trigger ${menuOpen ? "is-open" : ""}`}
                    data-nexus-no-drag
                    title="单击切换项目或导出模板，双击重命名"
                    onClick={() => setMenuOpen((v) => !v)}
                    onDoubleClick={(e) => {
                      e.stopPropagation();
                      setMenuOpen(false);
                      setTitleDraft(activeProject.name);
                      setEditingTitle(true);
                    }}
                  >
                    <span className="project-switcher-name">{activeProject.name}</span>
                    <ChevronDown size={13} className="project-switcher-caret" />
                  </button>
                )}

                {menuOpen && (
                  <div className="project-switcher-menu" data-nexus-no-drag>
                    <button
                      type="button"
                      className="switcher-item"
                      onClick={() => {
                        setMenuOpen(false);
                        setTitleDraft(activeProject.name);
                        setEditingTitle(true);
                      }}
                    >
                      <Pencil size={13} />
                      <span>重命名当前画布</span>
                    </button>
                    <button
                      type="button"
                      className="switcher-item"
                      onClick={() => {
                        setMenuOpen(false);
                        onExportWorkflowJson();
                      }}
                    >
                      <Download size={13} />
                      <span>导出模板</span>
                    </button>
                    <button
                      type="button"
                      className="switcher-item"
                      onClick={() => {
                        setMenuOpen(false);
                        onCreateBlank();
                      }}
                    >
                      <Plus size={13} />
                      <span>新建空白画布</span>
                    </button>
                    <button
                      type="button"
                      className="switcher-item"
                      onClick={() => {
                        setMenuOpen(false);
                        onExitProject();
                      }}
                    >
                      <Home size={13} />
                      <span>返回项目画廊</span>
                    </button>

                    {recentOthers.length > 0 && (
                      <>
                        <div className="switcher-divider" />
                        <div className="switcher-section-label">切换最近项目</div>
                        {recentOthers.map((proj) => (
                          <button
                            key={proj.id}
                            type="button"
                            className="switcher-item"
                            onClick={() => {
                              setMenuOpen(false);
                              onOpenProject(proj.id);
                            }}
                          >
                            <FolderOpen size={12} className="switcher-muted-icon" />
                            <span className="switcher-proj-name">{proj.name}</span>
                            <span className="switcher-proj-meta">{proj.nodeCount} 节点</span>
                          </button>
                        ))}
                      </>
                    )}
                  </div>
                )}
              </div>
            </div>
          ) : (
            <div className="brand-pill-wrap">
              <span className="brand-mark" aria-hidden="true">
                <svg viewBox="0 0 24 24" width="18" height="18" fill="none">
                  <path
                    d="M5.5 16.5L10.2 8.2L14.5 14.2L18.5 7.5"
                    stroke="#f9cf00"
                    strokeWidth="2.1"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                  <circle cx="5.5" cy="16.5" r="2.1" fill="#f9cf00" />
                  <circle cx="10.2" cy="8.2" r="2.1" fill="#f5f5f7" />
                  <circle cx="18.5" cy="7.5" r="2.1" fill="#f9cf00" />
                </svg>
              </span>
              <span className="brand-wordmark">Nexus Tripo Canvas</span>
            </div>
          ),
          leftSlot,
        )}

      {centerSlot &&
        createPortal(
          activeProject ? (
            <div className="topbar-center-capsule" data-nexus-no-drag>
              <div className="segmented topbar-mode-switch">
                <button
                  type="button"
                  className={`segmented-btn ${activeProject.mode === "control" ? "active" : ""}`}
                  title="在生图、3D 成模、拆件与重拓扑等检查点暂停，确认后再继续"
                  onClick={() => onChangeRunMode("control")}
                >
                  控制模式
                </button>
                <button
                  type="button"
                  className={`segmented-btn ${activeProject.mode === "auto" ? "active" : ""}`}
                  title="自动串联全流程，超过阈值前弹出逐节点费用确认"
                  onClick={() => onChangeRunMode("auto")}
                >
                  自动模式
                </button>
              </div>

              {isRunning ? (
                <div className="topbar-running-group">
                  <button
                    type="button"
                    className="btn btn-danger btn-pill topbar-run-cta"
                    onClick={() => latestRun && onStopRun(latestRun.id)}
                  >
                    <Square size={10} fill="currentColor" />
                    <span>停止后续节点</span>
                  </button>
                  {runningStageText && (
                    <span className="topbar-phase-pill">
                      <span className="phase-pulse-dot" />
                      <span>{runningStageText}</span>
                    </span>
                  )}
                </div>
              ) : isPaused && latestRun ? (
                <button
                  type="button"
                  className="btn btn-primary btn-pill topbar-run-cta"
                  onClick={() => onContinueRun(latestRun.id)}
                >
                  <Play size={12} fill="currentColor" />
                  <span>继续下一步</span>
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary btn-pill topbar-run-cta"
                  onClick={onRunWorkflow}
                >
                  <Play size={12} fill="currentColor" />
                  <span>运行画布</span>
                  {pendingCredits > 0 && (
                    <span className="run-credit-badge tabular-nums">
                      <TripoCoin variant="dark" size={14} />
                      <span>{pendingCredits}</span>
                    </span>
                  )}
                </button>
              )}
            </div>
          ) : null,
          centerSlot,
        )}

      {rightSlot &&
        createPortal(
          !connection.online ? (
            <div className="topbar-status-capsule" data-nexus-no-drag>
              <button
                type="button"
                className="status-cap-main"
                title="Blender 当前已关闭联网权限，点击查看连接与缓存设置"
                onClick={onOpenSettings}
              >
                <span className="status-dot offline" />
                <span>离线模式</span>
              </button>
              <span className="status-cap-sep" aria-hidden="true" />
              <button
                type="button"
                className="status-cap-gear"
                title="连接与本机存储设置"
                aria-label="连接与本机存储设置"
                onClick={onOpenSettings}
              >
                <Settings size={13} />
              </button>
            </div>
          ) : connection.connected ? (
            <div className="topbar-status-capsule" data-nexus-no-drag>
              <button
                type="button"
                className="status-cap-main tabular-nums"
                title="查看 Tripo 可用积分余额与连接状态"
                onClick={onOpenSettings}
              >
                <TripoCoin variant="yellow" size={15} />
                <span className="balance-pill-text">
                  {connection.balance !== null
                    ? Math.round(connection.balance).toLocaleString()
                    : "已连接"}
                </span>
              </button>
              <span className="status-cap-sep" aria-hidden="true" />
              <button
                type="button"
                className="status-cap-gear"
                title="连接与本机存储设置"
                aria-label="连接与本机存储设置"
                onClick={onOpenSettings}
              >
                <Settings size={13} />
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="btn btn-primary btn-xs btn-pill topbar-setup-cta"
              data-nexus-no-drag
              title="配置 Tripo API 密钥后即可运行云端节点"
              onClick={onOpenSettings}
            >
              <KeyRound size={12} />
              <span>配置密钥</span>
            </button>
          ),
          rightSlot,
        )}
    </>
  );
};
