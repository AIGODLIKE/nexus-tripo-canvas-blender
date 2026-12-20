/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Home / Gallery view: unified 4-column Recent Projects & Studio Inspiration Templates. */

import React, { useState } from "react";
import { ArrowRight, FileUp, Pencil, Plus, Trash2 } from "lucide-react";
import { TripoCoin } from "./TripoCoin";
import { formatShortTimestamp, getTemplateCoverSrc } from "../utils/assets";
import type { ProjectSummary, TemplateSummary } from "../types";

interface HomeViewProps {
  projects: ProjectSummary[];
  templates: TemplateSummary[];
  onCreateBlank: () => void;
  onCreateFromTemplate: (templateId: string) => void;
  onOpenProject: (projectId: string) => void;
  onRenameProject: (projectId: string, nextName: string) => void;
  onDeleteProject: (projectId: string) => void;
  onOpenImportModal: () => void;
}

/** Original clean-room mini workflow schematic reflecting a project's node count. */
const ProjectMiniGraphSvg: React.FC<{ nodeCount: number }> = ({ nodeCount }) => {
  const count = Math.max(1, Math.min(nodeCount || 1, 5));
  const coords =
    count === 1
      ? [{ x: 132, y: 54, c: "#3c3f46" }]
      : count === 2
        ? [
            { x: 64, y: 54, c: "#2563eb" },
            { x: 196, y: 54, c: "#6d4aff" },
          ]
        : count === 3
          ? [
              { x: 40, y: 54, c: "#3c3f46" },
              { x: 132, y: 54, c: "#6d4aff" },
              { x: 224, y: 54, c: "#16a34a" },
            ]
          : count === 4
            ? [
                { x: 28, y: 54, c: "#3c3f46" },
                { x: 102, y: 36, c: "#2563eb" },
                { x: 176, y: 68, c: "#6d4aff" },
                { x: 244, y: 54, c: "#16a34a" },
              ]
            : [
                { x: 22, y: 54, c: "#3c3f46" },
                { x: 84, y: 34, c: "#2563eb" },
                { x: 146, y: 58, c: "#6d4aff" },
                { x: 204, y: 38, c: "#0d9488" },
                { x: 254, y: 62, c: "#16a34a" },
              ];

  return (
    <svg className="project-preview-svg" viewBox="0 0 320 180" fill="none" aria-hidden="true">
      {coords.slice(0, -1).map((pt, idx) => {
        const next = coords[idx + 1];
        const x1 = pt.x + 48;
        const y1 = pt.y + 34;
        const x2 = next.x;
        const y2 = next.y + 34;
        const mx = (x1 + x2) / 2;
        return (
          <path
            key={idx}
            d={`M${x1} ${y1} C${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`}
            stroke="rgba(255,255,255,0.18)"
            strokeWidth="1.5"
          />
        );
      })}
      {coords.map((pt, idx) => (
        <g key={idx}>
          <rect
            x={pt.x}
            y={pt.y}
            width="48"
            height="68"
            rx="10"
            fill="#17181d"
            stroke="rgba(255,255,255,0.11)"
            strokeWidth="1.1"
          />
          <rect x={pt.x + 6} y={pt.y - 10} width="22" height="7" rx="3.5" fill={pt.c} opacity="0.9" />
          <circle cx={pt.x + 48} cy={pt.y + 34} r="2.8" fill="#222429" stroke="rgba(255,255,255,0.4)" strokeWidth="1" />
        </g>
      ))}
    </svg>
  );
};

export const HomeView: React.FC<HomeViewProps> = ({
  projects,
  templates,
  onCreateBlank,
  onCreateFromTemplate,
  onOpenProject,
  onRenameProject,
  onDeleteProject,
  onOpenImportModal,
}) => {
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const commitRename = (projectId: string) => {
    setRenamingId(null);
    const cleaned = renameDraft.trim();
    if (cleaned) {
      onRenameProject(projectId, cleaned);
    }
  };

  return (
    <div className="home-view">
      <div className="home-container">
        {/* Section 1: Recent Projects */}
        <section className="home-section">
          <div className="home-section-head">
            <div className="home-section-title-group">
              <h2 className="home-section-title">最近项目</h2>
              <span className="home-section-sub">项目与产物安全保存在本机 Blender 扩展用户目录</span>
            </div>
            <button type="button" className="btn btn-ghost-pill" onClick={onOpenImportModal}>
              <FileUp size={13} />
              <span>导入模板</span>
            </button>
          </div>

          <div className="home-gallery-grid">
            {/* Hero Create New Canvas Card */}
            <button
              type="button"
              className="hero-create-card"
              onClick={onCreateBlank}
              title="新建一个空白节点工作流画布"
            >
              <div className="hero-create-stage">
                <svg
                  className="hero-create-bg-svg"
                  viewBox="0 0 320 180"
                  fill="none"
                  aria-hidden="true"
                >
                  <rect
                    x="18"
                    y="38"
                    width="74"
                    height="88"
                    rx="14"
                    stroke="rgba(255,255,255,0.08)"
                    strokeWidth="1.2"
                  />
                  <rect
                    x="228"
                    y="48"
                    width="74"
                    height="88"
                    rx="14"
                    stroke="rgba(255,255,255,0.08)"
                    strokeWidth="1.2"
                  />
                  <path
                    d="M92 82 C138 82, 182 92, 228 92"
                    stroke="rgba(249,207,0,0.28)"
                    strokeWidth="1.5"
                    strokeDasharray="4 4"
                  />
                  <circle cx="92" cy="82" r="4" fill="#101114" stroke="rgba(249,207,0,0.65)" strokeWidth="1.5" />
                  <circle cx="228" cy="92" r="4" fill="#101114" stroke="rgba(249,207,0,0.65)" strokeWidth="1.5" />
                </svg>
                <span className="hero-plus-pill">
                  <Plus size={19} strokeWidth={2.6} />
                </span>
              </div>
              <div className="hero-create-footer">
                <span className="hero-create-label">新建空白画布</span>
                <span className="hero-create-sub">从零搭建节点式 3D 流水线</span>
              </div>
            </button>

            {projects.map((proj) => (
              <div
                key={proj.id}
                className="project-gallery-card"
                onClick={() => {
                  if (renamingId !== proj.id) onOpenProject(proj.id);
                }}
              >
                <div className="project-preview-frame">
                  <ProjectMiniGraphSvg nodeCount={proj.nodeCount} />

                  <span className="project-mode-chip">
                    {proj.mode === "auto" ? "自动模式" : "控制模式"}
                  </span>

                  <div
                    className={`project-float-actions ${confirmDeleteId === proj.id ? "is-confirming" : ""}`}
                    onClick={(e) => e.stopPropagation()}
                  >
                    {confirmDeleteId === proj.id ? (
                      <div className="project-confirm-pill">
                        <button
                          type="button"
                          className="confirm-del-btn"
                          onClick={() => {
                            setConfirmDeleteId(null);
                            onDeleteProject(proj.id);
                          }}
                        >
                          确认删除
                        </button>
                        <button
                          type="button"
                          className="confirm-cancel-btn"
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          取消
                        </button>
                      </div>
                    ) : (
                      <>
                        <button
                          type="button"
                          className="project-icon-btn"
                          title="重命名项目"
                          aria-label="重命名项目"
                          onClick={() => {
                            setRenamingId(proj.id);
                            setRenameDraft(proj.name);
                          }}
                        >
                          <Pencil size={12} />
                        </button>
                        <button
                          type="button"
                          className="project-icon-btn is-danger"
                          title="删除项目"
                          aria-label="删除项目"
                          onClick={() => setConfirmDeleteId(proj.id)}
                        >
                          <Trash2 size={12} />
                        </button>
                      </>
                    )}
                  </div>
                </div>

                <div className="project-gallery-footer">
                  {renamingId === proj.id ? (
                    <input
                      className="field-input project-inline-input"
                      value={renameDraft}
                      autoFocus
                      onClick={(e) => e.stopPropagation()}
                      onChange={(e) => setRenameDraft(e.target.value)}
                      onBlur={() => commitRename(proj.id)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") commitRename(proj.id);
                        if (e.key === "Escape") setRenamingId(null);
                      }}
                    />
                  ) : (
                    <div className="project-card-title" title={proj.name}>
                      {proj.name}
                    </div>
                  )}
                  <div className="project-card-sub tabular-nums">
                    {proj.nodeCount} 个节点 · {formatShortTimestamp(proj.updatedAt)}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Section 2: Inspiration Templates (4 Studio Cover Cards) */}
        <section className="home-section">
          <div className="home-section-head">
            <div className="home-section-title-group">
              <h2 className="home-section-title">灵感模板</h2>
              <span className="home-section-sub">点击即可生成完整工作流画布，默认开启控制模式检查点</span>
            </div>
          </div>

          <div className="home-gallery-grid">
            {templates.map((tmpl) => {
              const coverSrc = getTemplateCoverSrc(tmpl.id);
              return (
                <div
                  key={tmpl.id}
                  className="template-cover-card"
                  onClick={() => onCreateFromTemplate(tmpl.id)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onCreateFromTemplate(tmpl.id);
                    }
                  }}
                >
                  <div className="template-cover-frame">
                    {coverSrc ? (
                      <img className="template-cover-img" src={coverSrc} alt={tmpl.name} />
                    ) : null}
                    <div className="template-cover-scrim" aria-hidden="true" />
                    <span className="template-cover-cta">
                      <span>使用模板</span>
                      <ArrowRight size={12} />
                    </span>
                  </div>
                  <div className="template-cover-footer">
                    <div className="template-cover-head">
                      <span className="template-cover-title" title={tmpl.name}>
                        {tmpl.name}
                      </span>
                      <div className="template-cover-pills tabular-nums">
                        <span className="template-node-pill">{tmpl.nodeCount} 节点</span>
                        <span className="template-credit-pill">
                          <TripoCoin variant="yellow" size={13} />
                          <span>{tmpl.estimatedCredits}</span>
                        </span>
                      </div>
                    </div>
                    <div className="template-cover-sub" title={tmpl.description}>
                      {tmpl.description}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      </div>
    </div>
  );
};
