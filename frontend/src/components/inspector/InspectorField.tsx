/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Individual Inspector form field renderer (Tripo switches, chips, selects, face slider, inputs). */

import React from "react";
import {
  buildNormalizedPatch,
  canUseSegmentedChips,
  filterFieldOptions,
  getFaceSliderBounds,
} from "./fieldRules";
import type { FieldSpec, NodeSpec } from "../../types";

interface InspectorFieldProps {
  nodeId: string;
  spec: NodeSpec;
  field: FieldSpec;
  params: Record<string, unknown>;
  hasImageInput: boolean;
  onChangeParams: (nodeId: string, patch: Record<string, unknown>, coalesceKey?: string) => void;
}

export const InspectorField: React.FC<InspectorFieldProps> = ({
  nodeId,
  spec,
  field,
  params,
  hasImageInput,
  onChangeParams,
}) => {
  const isLockedByPbrPreset =
    spec.type === "texture" &&
    Boolean(params.pbr_preset) &&
    ["pbr", "delight", "texture_quality"].includes(field.key);
  const rawVal = isLockedByPbrPreset
    ? field.key === "texture_quality"
      ? "detailed"
      : true
    : params[field.key] !== undefined
      ? params[field.key]
      : field.default;

  if (field.kind === "bool") {
    const checked = Boolean(rawVal);
    return (
      <label className={`field-toggle ${isLockedByPbrPreset ? "is-locked" : ""}`}>
        <span className="field-toggle-label">
          {field.label}
          {isLockedByPbrPreset ? "（由 PBR 预设锁定）" : ""}
        </span>
        <span className={`toggle-switch ${checked ? "is-on" : ""}`}>
          <input
            type="checkbox"
            className="toggle-switch-input"
            disabled={isLockedByPbrPreset}
            checked={checked}
            onChange={(e) => {
              const patch = buildNormalizedPatch(spec, params, field.key, e.target.checked);
              onChangeParams(nodeId, patch);
            }}
          />
          <span className="toggle-switch-thumb" />
        </span>
      </label>
    );
  }

  if (field.kind === "select") {
    const opts = filterFieldOptions(spec, field, params, hasImageInput);
    const isNumeric = opts.length > 0 && typeof opts[0].value === "number";
    const valStr = rawVal === null || rawVal === undefined ? "" : String(rawVal);
    const valMatchesOption = opts.some((o) => String(o.value) === valStr);

    if (canUseSegmentedChips(field, opts) && valMatchesOption) {
      return (
        <div className="field-group">
          <span className="field-label">
            {field.label}
            {isLockedByPbrPreset ? "（由 PBR 预设锁定）" : ""}
          </span>
          <div className="inspector-chip-group">
            {opts.map((opt) => {
              const active = String(opt.value) === valStr;
              return (
                <button
                  key={String(opt.value)}
                  type="button"
                  disabled={isLockedByPbrPreset}
                  className={`inspector-chip-btn ${active ? "active" : ""}`}
                  onClick={() => {
                    const nextVal = isNumeric ? Number(opt.value) : opt.value;
                    onChangeParams(nodeId, buildNormalizedPatch(spec, params, field.key, nextVal));
                  }}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>
      );
    }

    return (
      <div className="field-group">
        <label className="field-label">
          {field.label}
          {isLockedByPbrPreset ? "（由 PBR 预设锁定）" : ""}
        </label>
        <select
          className={`field-select ${!valMatchesOption ? "is-invalid-value" : ""}`}
          disabled={isLockedByPbrPreset}
          value={valStr}
          onChange={(e) => {
            const nextVal = isNumeric ? Number(e.target.value) : e.target.value;
            onChangeParams(nodeId, buildNormalizedPatch(spec, params, field.key, nextVal));
          }}
        >
          {!valMatchesOption && (
            <option value={valStr} disabled>
              {valStr || "空"}（当前模式不支持，请重新选择）
            </option>
          )}
          {opts.map((opt) => (
            <option key={String(opt.value)} value={String(opt.value)}>
              {opt.label}
            </option>
          ))}
        </select>
      </div>
    );
  }

  if (field.kind === "int" && field.key === "face_limit") {
    const bounds = getFaceSliderBounds(spec, params);
    const numVal = typeof rawVal === "number" && Number.isFinite(rawVal) ? rawVal : null;
    const sliderVal =
      numVal !== null ? Math.min(bounds.max, Math.max(bounds.min, numVal)) : bounds.min;

    return (
      <div className="field-group">
        <div className="field-label-row">
          <label className="field-label">{field.label}</label>
          <button
            type="button"
            className={`field-auto-btn ${numVal === null ? "is-active" : ""}`}
            onClick={() => onChangeParams(nodeId, { face_limit: null })}
          >
            自动
          </button>
        </div>
        <div className="slider-row">
          <input
            type="range"
            className="tripo-slider"
            min={bounds.min}
            max={bounds.max}
            step={bounds.step}
            value={sliderVal}
            onChange={(e) =>
              onChangeParams(nodeId, { face_limit: Number(e.target.value) }, `${nodeId}:face_limit`)
            }
          />
          <input
            type="number"
            className="field-input slider-num-input tabular-nums"
            value={numVal === null ? "" : String(numVal)}
            min={field.min}
            max={field.max}
            placeholder="自动"
            onChange={(e) => {
              const txt = e.target.value.trim();
              if (!txt) {
                onChangeParams(nodeId, { face_limit: null }, `${nodeId}:face_limit`);
              } else {
                const parsed = parseInt(txt, 10);
                if (Number.isFinite(parsed)) {
                  onChangeParams(nodeId, { face_limit: parsed }, `${nodeId}:face_limit`);
                }
              }
            }}
          />
        </div>
        <div className="slider-bounds tabular-nums">
          <span>{bounds.min.toLocaleString()}</span>
          <span>{bounds.max.toLocaleString()}</span>
        </div>
      </div>
    );
  }

  if (field.kind === "textarea") {
    return (
      <div className="field-group">
        <label className="field-label">{field.label}</label>
        <textarea
          className="field-textarea"
          value={String(rawVal || "")}
          placeholder={field.placeholder || ""}
          onChange={(e) =>
            onChangeParams(nodeId, { [field.key]: e.target.value }, `${nodeId}:${field.key}`)
          }
        />
      </div>
    );
  }

  if (field.kind === "int") {
    return (
      <div className="field-group">
        <label className="field-label">{field.label}</label>
        <input
          type="number"
          className="field-input tabular-nums"
          value={rawVal === null || rawVal === undefined ? "" : String(rawVal)}
          min={field.min}
          max={field.max}
          placeholder="留空自动"
          onChange={(e) => {
            const txt = e.target.value.trim();
            if (!txt) {
              onChangeParams(nodeId, { [field.key]: null }, `${nodeId}:${field.key}`);
            } else {
              const num = parseInt(txt, 10);
              if (Number.isFinite(num)) {
                onChangeParams(nodeId, { [field.key]: num }, `${nodeId}:${field.key}`);
              }
            }
          }}
        />
      </div>
    );
  }

  return (
    <div className="field-group">
      <label className="field-label">{field.label}</label>
      <input
        type="text"
        className="field-input"
        maxLength={field.maxLength}
        value={String(rawVal || "")}
        placeholder={field.placeholder || ""}
        onChange={(e) =>
          onChangeParams(nodeId, { [field.key]: e.target.value }, `${nodeId}:${field.key}`)
        }
      />
    </div>
  );
};
