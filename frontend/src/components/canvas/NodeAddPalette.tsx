/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Searchable categorized floating palette for inserting any of the 13 workflow nodes. */

import React, { useMemo, useState } from "react";
import { Search } from "lucide-react";
import { CATEGORY_ORDER } from "../../utils/graph";
import { renderNodeIcon } from "../../utils/nodeIcons";
import type { CatalogData } from "../../types";

interface NodeAddPaletteProps {
  catalog: CatalogData;
  onAddNode: (nodeType: string) => void;
  onClose: () => void;
  floatingPos?: { left: number; top: number } | null;
}

export const NodeAddPalette: React.FC<NodeAddPaletteProps> = ({
  catalog,
  onAddNode,
  onClose,
  floatingPos,
}) => {
  const [query, setQuery] = useState("");
  const needle = query.trim().toLowerCase();

  const grouped = useMemo(() => {
    return CATEGORY_ORDER.map(([cat, label]) => {
      const items = catalog.nodes.filter((item) => {
        if (item.category !== cat) return false;
        if (!needle) return true;
        return (
          item.label.toLowerCase().includes(needle) ||
          item.shortLabel.toLowerCase().includes(needle) ||
          item.description.toLowerCase().includes(needle)
        );
      });
      return { cat, label, items };
    }).filter((group) => group.items.length > 0);
  }, [catalog.nodes, needle]);

  const firstItem = grouped[0]?.items[0] || null;

  const style: React.CSSProperties | undefined = floatingPos
    ? {
        position: "fixed",
        left: Math.min(floatingPos.left, Math.max(12, window.innerWidth - 284)),
        top: Math.min(floatingPos.top, Math.max(60, window.innerHeight - 436)),
      }
    : undefined;

  return (
    <div
      className={`add-node-menu ${floatingPos ? "is-floating" : ""}`}
      style={style}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="add-menu-search">
        <Search size={13} className="add-menu-search-icon" />
        <input
          type="text"
          className="add-menu-search-input"
          placeholder="搜索节点名称或用途…"
          value={query}
          autoFocus
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && firstItem) {
              e.preventDefault();
              onAddNode(firstItem.type);
            } else if (e.key === "Escape") {
              e.preventDefault();
              onClose();
            }
          }}
        />
      </div>

      <div className="add-menu-list">
        {grouped.length === 0 ? (
          <div className="add-menu-empty">未找到匹配的节点</div>
        ) : (
          grouped.map(({ cat, label, items }) => (
            <div key={cat} className="add-menu-section">
              <div className="add-menu-group-label">{label}</div>
              {items.map((item) => (
                <button
                  key={item.type}
                  type="button"
                  className="add-menu-item"
                  onClick={() => onAddNode(item.type)}
                >
                  <span className={`add-menu-icon cat-${item.category}`}>
                    {renderNodeIcon(item.type, 13)}
                  </span>
                  <span className="add-menu-copy">
                    <span className="add-menu-item-label">{item.label}</span>
                    <span className="add-menu-item-desc">{item.description}</span>
                  </span>
                </button>
              ))}
            </div>
          ))
        )}
      </div>
    </div>
  );
};
