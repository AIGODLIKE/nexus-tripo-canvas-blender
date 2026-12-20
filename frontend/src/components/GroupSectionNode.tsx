/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Resizable translucent stage group container on the infinite canvas. */

import React, { useEffect, useState } from "react";
import { NodeResizer, type NodeProps } from "@xyflow/react";
import { X } from "lucide-react";

export interface GroupSectionData extends Record<string, unknown> {
  groupId: string;
  label: string;
  onRenameGroup: (groupId: string, nextLabel: string) => void;
  onDeleteGroup: (groupId: string) => void;
}

export const GroupSectionNode: React.FC<NodeProps> = React.memo(({ data, selected }) => {
  const d = data as unknown as GroupSectionData;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(d.label || "新建分组");

  useEffect(() => {
    if (!editing) {
      setDraft(d.label || "新建分组");
    }
  }, [d.label, editing]);

  const commit = () => {
    setEditing(false);
    const trimmed = draft.trim();
    if (trimmed && trimmed !== d.label) {
      d.onRenameGroup(d.groupId, trimmed);
    } else {
      setDraft(d.label);
    }
  };

  return (
    <div className={`group-section-node ${selected ? "selected" : ""}`}>
      <NodeResizer
        minWidth={336}
        minHeight={380}
        isVisible={selected}
        lineStyle={{ borderColor: "rgba(249, 207, 0, 0.55)" }}
        handleStyle={{ width: 8, height: 8, background: "#f9cf00", borderRadius: 2 }}
      />
      <div
        className="group-banner nodrag nopan"
        onDoubleClick={() => {
          setDraft(d.label);
          setEditing(true);
        }}
        title="双击重命名分组"
      >
        {editing ? (
          <input
            className="group-banner-input"
            value={draft}
            autoFocus
            onChange={(e) => setDraft(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => {
              if (e.key === "Enter") commit();
              if (e.key === "Escape") {
                setDraft(d.label);
                setEditing(false);
              }
            }}
          />
        ) : (
          <span>{d.label}</span>
        )}
        <button
          type="button"
          className="group-delete-btn nodrag nopan"
          title="删除分组框（保留内部节点）"
          onClick={(ev) => {
            ev.stopPropagation();
            d.onDeleteGroup(d.groupId);
          }}
        >
          <X size={11} />
        </button>
      </div>
    </div>
  );
});

GroupSectionNode.displayName = "GroupSectionNode";
