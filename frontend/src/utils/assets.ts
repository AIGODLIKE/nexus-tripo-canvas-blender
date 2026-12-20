/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Shared asset classification, static media lookup, and formatting helpers. */

import type { AssetRecord } from "../types";

export const MODEL_ASSET_KINDS = new Set(["model", "parts_model", "rigged_model", "export"]);

const BLENDER_IMPORTABLE_EXTS = [".glb", ".gltf", ".fbx", ".obj", ".stl"] as const;

export const BLENDER_IMPORT_BLOCKED_TIP =
  "Blender 暂不支持直接导入当前格式（仅支持 GLB/GLTF/FBX/OBJ/STL 与图片），请点击“保存到本机”导出文件";

export function is3DAsset(asset?: AssetRecord | null): boolean {
  if (!asset) return false;
  return MODEL_ASSET_KINDS.has(asset.kind);
}

export function isBlenderImportable(asset?: AssetRecord | null): boolean {
  if (!asset) return false;
  if (asset.kind === "image") return true;
  const fp = asset.filePath.toLowerCase();
  return BLENDER_IMPORTABLE_EXTS.some((ext) => fp.endsWith(ext));
}

export function canViewInThree(asset?: AssetRecord | null): boolean {
  if (!asset || !is3DAsset(asset)) return false;
  return asset.filePath.toLowerCase().endsWith(".glb");
}

export function getTemplateCoverSrc(templateId: string): string | undefined {
  return window.__NEXUS_CANVAS_ASSETS?.covers?.[templateId];
}

export function formatShortTimestamp(ts: number): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
