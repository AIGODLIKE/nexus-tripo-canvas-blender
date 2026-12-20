/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Inspector field visibility, option filtering, atomic parameter normalization, and slider bounds. */

import type { FieldOption, FieldSpec, NodeSpec } from "../../types";

export const SEGMENTED_FIELD_KEYS = new Set([
  "media_kind",
  "capture_mode",
  "geometry_quality",
  "output_format",
  "variants",
  "texture_alignment",
  "segmentation_granularity",
  "granularity",
  "completion_mode",
  "texture_size",
  "texture_format",
  "spec",
]);

export const ADVANCED_FIELD_KEYS: Record<string, Set<string>> = {
  hd_model: new Set([
    "negative_prompt",
    "auto_size",
    "export_uv",
    "enable_image_autofix",
    "model_seed",
    "texture_seed",
  ]),
  smart_mesh: new Set([
    "negative_prompt",
    "auto_size",
    "export_uv",
    "enable_image_autofix",
    "model_seed",
    "texture_seed",
  ]),
  texture: new Set(["bake", "texture_seed"]),
  output: new Set(["fbx_preset", "export_orientation", "texture_size", "texture_format", "bake"]),
};

export const MULTIVIEW_VIEWS: Array<[string, string]> = [
  ["front", "正面"],
  ["left", "左侧"],
  ["back", "背面"],
  ["right", "右侧"],
];

export function isAnimationCompatible(preset: string, rigType: string): boolean {
  if (!preset) return true;
  const parts = preset.split(":");
  const targetRig = parts.length === 3 ? parts[1] : "biped";
  return targetRig === rigType;
}

export function shouldShowField(
  spec: NodeSpec,
  field: FieldSpec,
  params: Record<string, unknown>,
  hasImageInput: boolean,
  hasMultiviewInput: boolean,
): boolean {
  const key = field.key;
  if (spec.type === "upload") {
    if (key === "auto_import") return params.media_kind === "model";
    return true;
  }
  if (spec.type === "blender_scene") {
    if (key === "normalize_import") return params.capture_mode !== "viewport";
    return true;
  }
  if (spec.type === "generate_image") {
    const model = String(params.model || "seedream_v5");
    if (key === "four_k") return model === "banana2" || model === "banana_pro";
    if (key === "quality") return model.startsWith("chat_image");
    return true;
  }
  if (spec.type === "hd_model" || spec.type === "smart_mesh") {
    const hasVisual = hasImageInput || hasMultiviewInput;
    if ((key === "prompt" || key === "negative_prompt") && hasVisual) return false;
    if (key === "enable_image_autofix") return hasImageInput && !hasMultiviewInput;
    if (spec.type === "smart_mesh" && key === "quad") {
      return String(params.model || "P2-20260801") === "P2-20260801";
    }
    const texOn = params.texture !== false;
    if (!texOn && ["pbr", "delight", "texture_quality", "texture_seed"].includes(key)) {
      return false;
    }
    return true;
  }
  if (spec.type === "segment") {
    const mode = String(params.mode || "auto");
    if (["model", "segmentation_granularity", "split_by_connectivity"].includes(key)) {
      return mode === "semantic" || mode === "auto";
    }
    if (["granularity", "hint"].includes(key)) {
      return mode === "smart_model" || mode === "smart_image" || mode === "auto";
    }
    return true;
  }
  if (spec.type === "retopo") {
    const model = String(params.model || "v3.0");
    if (key === "smart_uv") return model === "v3.0";
    if ((key === "bake" || key === "part_names") && model === "v1.0") return false;
    return true;
  }
  if (spec.type === "rig") {
    if (key === "spec") return String(params.rig_type || "biped") === "biped";
    if (key === "animate_in_place") return Boolean(params.animation);
    return true;
  }
  if (spec.type === "output") {
    const mode = String(params.output_mode || "blender_import");
    if (key === "output_mode") return true;
    if (key === "restore_transform") return mode === "blender_import";
    if (key === "auto_restore") return mode === "viewport_place";
    if (mode !== "convert_export") return false;
    if (key === "fbx_preset") {
      return String(params.format || "GLTF") === "FBX" || Boolean(params.quad);
    }
    return true;
  }
  return true;
}

export function filterFieldOptions(
  spec: NodeSpec,
  field: FieldSpec,
  params: Record<string, unknown>,
  hasImageInput: boolean,
): FieldOption[] {
  const opts = field.options || [];
  if (spec.type === "generate_image") {
    if (field.key === "model" && hasImageInput) {
      return opts.filter((o) => o.value !== "seedream_v4");
    }
    if (field.key === "template") {
      return hasImageInput
        ? opts.filter((o) => o.value !== "asset_extraction")
        : opts.filter((o) => o.value !== "3d_enhance");
    }
    if (field.key === "quality") {
      const m = String(params.model || "");
      if (m === "chat_image_2") {
        return opts.filter((o) => ["low", "medium", "high"].includes(String(o.value)));
      }
    }
  }
  if (spec.type === "rig" && field.key === "animation") {
    const rigType = String(params.rig_type || "biped");
    return opts.filter((o) => isAnimationCompatible(String(o.value), rigType));
  }
  return opts;
}

/**
 * Normalize dependent parameters atomically in the same patch so hiding a control
 * or switching a model/mode never leaves stale incompatible values in `node.params`.
 */
export function buildNormalizedPatch(
  spec: NodeSpec,
  params: Record<string, unknown>,
  key: string,
  nextVal: unknown,
): Record<string, unknown> {
  const patch: Record<string, unknown> = { [key]: nextVal };

  if (spec.type === "generate_image" && key === "model") {
    const m = String(nextVal || "");
    if (m !== "banana2" && m !== "banana_pro") {
      patch.four_k = false;
    }
    if (m === "chat_image_2") {
      const curQ = String(params.quality || "low");
      if (!["low", "medium", "high"].includes(curQ)) {
        patch.quality = "high";
      }
    }
  }

  if (spec.type === "retopo" && key === "model") {
    const m = String(nextVal || "v3.0");
    if (m !== "v3.0") {
      patch.smart_uv = false;
    }
    if (m === "v1.0") {
      patch.bake = false;
      patch.part_names = "";
    }
  }

  if (spec.type === "hd_model") {
    if (key === "generate_parts" && nextVal === true) {
      patch.texture = false;
      patch.pbr = false;
      patch.delight = false;
      patch.quad = false;
      patch.smart_low_poly = false;
    } else if (
      (key === "texture" || key === "quad" || key === "smart_low_poly") &&
      nextVal === true &&
      params.generate_parts
    ) {
      patch.generate_parts = false;
    } else if (key === "texture" && nextVal === false) {
      patch.pbr = false;
      patch.delight = false;
    }
    const nextLowPoly = key === "smart_low_poly" ? Boolean(nextVal) : Boolean(params.smart_low_poly);
    const nextQuad = key === "quad" ? Boolean(nextVal) : Boolean(params.quad);
    if (nextLowPoly && typeof params.face_limit === "number" && Number.isFinite(params.face_limit)) {
      const hi = nextQuad ? 10000 : 20000;
      if (params.face_limit < 500) patch.face_limit = 500;
      else if (params.face_limit > hi) patch.face_limit = hi;
    }
  }

  if (spec.type === "smart_mesh") {
    if (key === "model" && nextVal === "P1-20260311") {
      patch.quad = false;
      if (typeof params.face_limit === "number" && Number.isFinite(params.face_limit)) {
        if (params.face_limit < 50) patch.face_limit = 50;
        else if (params.face_limit > 20000) patch.face_limit = 20000;
      }
    } else if (key === "quad" && nextVal === true) {
      if (typeof params.face_limit === "number" && Number.isFinite(params.face_limit)) {
        if (params.face_limit > 25000) patch.face_limit = 25000;
      }
    } else if (key === "texture" && nextVal === false) {
      patch.pbr = false;
      patch.delight = false;
    }
  }

  if (spec.type === "texture" && key === "pbr_preset" && nextVal === true) {
    patch.pbr = true;
    patch.delight = true;
    patch.texture_quality = "detailed";
  }

  if (spec.type === "rig" && key === "rig_type") {
    const curAnim = String(params.animation || "");
    if (!isAnimationCompatible(curAnim, String(nextVal))) {
      patch.animation = "";
    }
  }

  return patch;
}

export function getFaceSliderBounds(spec: NodeSpec, params: Record<string, unknown>) {
  if (spec.type === "smart_mesh") {
    const isP1 = String(params.model || "").startsWith("P1");
    const isQuad = !isP1 && params.quad !== false;
    return { min: isP1 ? 50 : 48, max: isP1 ? 20000 : isQuad ? 25000 : 50000, step: 500 };
  }
  if (spec.type === "hd_model" && params.smart_low_poly) {
    return { min: 500, max: params.quad ? 10000 : 20000, step: 500 };
  }
  return { min: 500, max: 100000, step: 500 };
}

export function canUseSegmentedChips(field: FieldSpec, opts: FieldOption[]): boolean {
  if (!SEGMENTED_FIELD_KEYS.has(field.key)) return false;
  if (opts.length < 2 || opts.length > 4) return false;
  return opts.every((o) => o.label.length <= 12);
}
