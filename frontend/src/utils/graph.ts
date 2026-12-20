/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Pure graph utilities: cloning, port resolution, connection guards, summaries, and asset lookup. */

import type { Connection } from "@xyflow/react";
import type {
  AssetRecord,
  GraphEdge,
  GraphGroup,
  GraphNode,
  NodeCategory,
  NodeRunRecord,
  NodeSpec,
  PortType,
  WorkflowGraph,
} from "../types";

export const NODE_CARD_WIDTH = 256;
export const NODE_CARD_HEIGHT = 256;

export function findContainingGroupId(
  pos: { x: number; y: number },
  groups: GraphGroup[] | undefined,
): string | undefined {
  if (!groups || groups.length === 0) return undefined;
  const cx = pos.x + NODE_CARD_WIDTH / 2;
  const cy = pos.y + NODE_CARD_HEIGHT / 2;
  let best: GraphGroup | null = null;
  let bestArea = Infinity;
  for (const grp of groups) {
    const inside =
      cx >= grp.pos.x &&
      cx <= grp.pos.x + grp.size.w &&
      cy >= grp.pos.y &&
      cy <= grp.pos.y + grp.size.h;
    if (!inside) continue;
    const area = grp.size.w * grp.size.h;
    if (area <= bestArea) {
      bestArea = area;
      best = grp;
    }
  }
  return best?.id;
}

export const CATEGORY_ORDER: Array<[NodeCategory, string]> = [
  ["input", "输入"],
  ["image", "图像"],
  ["model3d", "三维建模"],
  ["process", "网格、贴图与绑定"],
  ["output", "场景交付与导出"],
];

export const PORT_TYPE_LABELS: Record<PortType, string> = {
  text: "文本",
  image: "图片",
  multiview: "四视图",
  model: "三维模型",
  parts_model: "分部件模型",
  rigged_model: "已绑骨模型",
};

const RIGGED_FORBIDDEN = new Set(["retopo", "segment", "complete", "smart_uv", "texture", "rig"]);
const INPUT_NODE_TYPES = new Set(["upload", "blender_scene"]);

export function cloneGraph(graph: WorkflowGraph): WorkflowGraph {
  return JSON.parse(JSON.stringify(graph)) as WorkflowGraph;
}

export function defaultParamsForSpec(spec: NodeSpec): Record<string, unknown> {
  const params: Record<string, unknown> = {};
  for (const field of spec.fields) {
    params[field.key] = field.default;
  }
  return params;
}

export function indexCatalogByType(nodes: NodeSpec[] | undefined): Record<string, NodeSpec> {
  const map: Record<string, NodeSpec> = {};
  for (const spec of nodes || []) {
    map[spec.type] = spec;
  }
  return map;
}

export function resolveOutputPortType(
  spec: NodeSpec,
  params: Record<string, unknown>,
): PortType | null {
  if (!spec.outputs.length) {
    return null;
  }
  if (spec.type === "upload") {
    return params.media_kind === "model" ? "model" : "image";
  }
  if (spec.type === "blender_scene") {
    return params.capture_mode === "viewport" ? "image" : "model";
  }
  return spec.outputs[0].type;
}

export function wouldCreateCycle(edges: GraphEdge[], source: string, target: string): boolean {
  if (source === target) return true;
  const adj = new Map<string, string[]>();
  for (const e of edges) {
    const list = adj.get(e.srcNode);
    if (list) {
      list.push(e.dstNode);
    } else {
      adj.set(e.srcNode, [e.dstNode]);
    }
  }
  const visited = new Set<string>([target]);
  const stack = [target];
  while (stack.length > 0) {
    const cur = stack.pop()!;
    const nexts = adj.get(cur);
    if (!nexts) continue;
    for (const n of nexts) {
      if (n === source) return true;
      if (!visited.has(n)) {
        visited.add(n);
        stack.push(n);
      }
    }
  }
  return false;
}

export function checkConnectionAllowed(
  graph: WorkflowGraph,
  catalogByType: Record<string, NodeSpec>,
  conn: Pick<Connection, "source" | "target" | "sourceHandle" | "targetHandle">,
): { ok: boolean; reason?: string } {
  if (!conn.source || !conn.target || !conn.sourceHandle || !conn.targetHandle) {
    return { ok: false };
  }
  if (conn.source === conn.target) {
    return { ok: false, reason: "节点不能连接到自身。" };
  }
  const srcNode = graph.nodes.find((n) => n.id === conn.source);
  const dstNode = graph.nodes.find((n) => n.id === conn.target);
  if (!srcNode || !dstNode) return { ok: false };
  const srcSpec = catalogByType[srcNode.type];
  const dstSpec = catalogByType[dstNode.type];
  if (!srcSpec || !dstSpec) return { ok: false };
  const srcType = resolveOutputPortType(srcSpec, srcNode.params || {});
  const dstPort = dstSpec.inputs.find((p) => p.id === conn.targetHandle);
  if (!srcType || !dstPort) return { ok: false };

  if (srcType === "rigged_model" && RIGGED_FORBIDDEN.has(dstNode.type)) {
    return {
      ok: false,
      reason: `已绑骨模型禁止连入「${dstSpec.label}」，请直接连接输出节点。`,
    };
  }
  if (dstNode.type === "complete" && srcType !== "parts_model") {
    return { ok: false, reason: "「部件补全」仅接受来自「部件拆分」的分部件模型。" };
  }
  if (!dstPort.accepts.includes(srcType)) {
    return {
      ok: false,
      reason: `端口不兼容：${PORT_TYPE_LABELS[srcType] || srcType} 无法接入 ${dstPort.label}。`,
    };
  }
  const alreadyConnected = graph.edges.some(
    (e) =>
      e.srcNode === conn.source &&
      e.srcPort === conn.sourceHandle &&
      e.dstNode === conn.target &&
      e.dstPort === conn.targetHandle,
  );
  if (alreadyConnected) {
    return { ok: false };
  }
  if (wouldCreateCycle(graph.edges, conn.source, conn.target)) {
    return { ok: false, reason: "不能创建循环连线，工作流必须为有向无环图。" };
  }
  return { ok: true };
}

/**
 * Resolve the currently active asset for a node.
 * For input nodes (upload / blender_scene), prefer the latest explicit `params.assetId`
 * over a previous run's `localAssetId` so replacing a file or re-capturing updates immediately.
 */
export function resolveNodeAsset(
  node: GraphNode,
  nodeStates: Record<string, NodeRunRecord>,
  assets: Record<string, AssetRecord>,
): AssetRecord | undefined {
  const paramAssetId =
    typeof node.params?.assetId === "string" && node.params.assetId
      ? node.params.assetId
      : undefined;
  const runAssetId = nodeStates[node.id]?.localAssetId || undefined;
  const aid = INPUT_NODE_TYPES.has(node.type)
    ? paramAssetId || runAssetId
    : runAssetId || paramAssetId;
  return aid ? assets[aid] : undefined;
}

export function resolveUpstreamAsset(
  node: GraphNode | null,
  graph: WorkflowGraph,
  nodeStates: Record<string, NodeRunRecord>,
  assets: Record<string, AssetRecord>,
): AssetRecord | undefined {
  if (!node) return undefined;
  const edge = graph.edges.find(
    (e) => e.dstNode === node.id && ["in", "model", "parts_model"].includes(e.dstPort),
  );
  if (!edge) return undefined;
  const srcNode = graph.nodes.find((n) => n.id === edge.srcNode);
  if (!srcNode) return undefined;
  return resolveNodeAsset(srcNode, nodeStates, assets);
}

/** Auto-normalize edge-dependent parameters when connections change on a graph. */
export function normalizeNodesForEdges(nodes: GraphNode[], edges: GraphEdge[]): GraphNode[] {
  return nodes.map((node) => {
    if (node.type !== "generate_image") return node;
    const hasImg = edges.some((e) => e.dstNode === node.id && e.dstPort === "image");
    const params = node.params || {};
    let changed = false;
    const nextParams = { ...params };
    if (hasImg && nextParams.model === "seedream_v4") {
      nextParams.model = "seedream_v5";
      changed = true;
    }
    if (hasImg && nextParams.template === "asset_extraction") {
      nextParams.template = "";
      changed = true;
    }
    if (!hasImg && nextParams.template === "3d_enhance") {
      nextParams.template = "";
      changed = true;
    }
    return changed ? { ...node, params: nextParams } : node;
  });
}

/** Produce pure Chinese node labels without leaking internal node IDs (appends #2 on duplicates). */
export function mapNodeLabels(
  nodes: Array<{ id: string; type: string }>,
  catalogByType: Record<string, NodeSpec>,
): Record<string, string> {
  const typeTotals = new Map<string, number>();
  for (const n of nodes) {
    typeTotals.set(n.type, (typeTotals.get(n.type) || 0) + 1);
  }
  const typeSeen = new Map<string, number>();
  const out: Record<string, string> = {};
  for (const n of nodes) {
    const base = catalogByType[n.type]?.label || n.type;
    const total = typeTotals.get(n.type) || 1;
    if (total > 1) {
      const idx = (typeSeen.get(n.type) || 0) + 1;
      typeSeen.set(n.type, idx);
      out[n.id] = `${base} #${idx}`;
    } else {
      out[n.id] = base;
    }
  }
  return out;
}

function formatFaceShort(val: unknown): string | null {
  const num = typeof val === "number" ? val : Number(val);
  if (!Number.isFinite(num) || num <= 0) return null;
  if (num >= 1000) {
    const k = num / 1000;
    return `${Number.isInteger(k) ? k : k.toFixed(1)}K 面`;
  }
  return `${Math.round(num)} 面`;
}

/** Concise one-line configuration chip rendered on empty workflow cards. */
export function summarizeNodeSpec(spec: NodeSpec, params: Record<string, unknown>): string | null {
  switch (spec.type) {
    case "upload":
      return params.media_kind === "model" ? "三维模型 · 最大 150 MB" : "参考图片 · PNG / JPG";
    case "blender_scene":
      return params.capture_mode === "viewport"
        ? "3D 视口截图"
        : params.normalize_import !== false
          ? "选中网格 · 归一化回填"
          : "选中网格";
    case "generate_image": {
      const modelMap: Record<string, string> = {
        seedream_v5: "Seedream 5",
        seedream_v4: "Seedream 4",
        banana: "Banana",
        banana2: "Banana 2",
        banana_pro: "Banana Pro",
        chat_image_2: "GPT Image 2",
        "chat_image_2.5_flare": "GPT 2.5 速度",
        "chat_image_2.5_sunburst": "GPT 2.5 精修",
      };
      const parts = [modelMap[String(params.model || "seedream_v5")] || "生图"];
      if (params.ratio) parts.push(String(params.ratio));
      if (Number(params.variants) > 1) parts.push(`${params.variants} 候选`);
      return parts.join(" · ");
    }
    case "multiview":
      return "正 / 左 / 背 / 右 四视图";
    case "hd_model": {
      const ver = String(params.model || "").includes("3.0") ? "H3.0" : "H3.1";
      const parts = [ver];
      if (params.geometry_quality === "detailed") parts.push("超清几何");
      if (params.generate_parts) parts.push("分部件");
      else if (params.texture !== false) parts.push(params.pbr !== false ? "PBR" : "贴图");
      const face = formatFaceShort(params.face_limit);
      if (face) parts.push(face);
      return parts.join(" · ");
    }
    case "smart_mesh": {
      const ver = String(params.model || "").startsWith("P1") ? "P1" : "P2";
      const parts = [ver];
      if (ver === "P2" && params.quad !== false) parts.push("四边面");
      const face = formatFaceShort(params.face_limit);
      if (face) parts.push(face);
      if (Number(params.variants) > 1) parts.push(`${params.variants} 变体`);
      return parts.join(" · ");
    }
    case "segment": {
      const modeMap: Record<string, string> = {
        auto: "自动拆分",
        semantic: "语义 v2.0",
        smart_model: "模型智能拆",
        smart_image: "图片智能拆",
      };
      return modeMap[String(params.mode || "auto")] || "部件拆分";
    }
    case "complete":
      return params.completion_mode === "quick_cap" ? "快速封口" : "AI 扩散补全";
    case "retopo": {
      const parts = [String(params.model || "v3.0")];
      const face = formatFaceShort(params.face_limit);
      if (face) parts.push(face);
      if (params.quad) parts.push("四边面");
      if (params.smart_uv && String(params.model || "v3.0") === "v3.0") parts.push("智能 UV");
      return parts.join(" · ");
    }
    case "smart_uv":
      return params.bake !== false ? "展开 UV · 保留烘焙" : "仅重展 UV";
    case "texture": {
      const qMap: Record<string, string> = {
        standard: "标准",
        fast: "快速 v3.5",
        detailed: "高清 4K",
        extreme: "极致 8K",
      };
      const parts = [
        params.pbr_preset ? "高清 4K" : qMap[String(params.texture_quality || "detailed")] || "贴图",
      ];
      if (params.pbr_preset || params.pbr !== false) parts.push("PBR");
      if (params.pbr_preset || params.delight) parts.push("去光");
      return parts.join(" · ");
    }
    case "rig": {
      const rigMap: Record<string, string> = {
        biped: "双足人形",
        quadruped: "四足动物",
        avian: "鸟类有翼",
        hexapod: "六足生物",
        octopod: "八足生物",
        serpentine: "蛇形生物",
        aquatic: "水生生物",
        others: "其他骨架",
      };
      const parts = [rigMap[String(params.rig_type || "biped")] || "绑骨"];
      if (params.animation) parts.push("附带动作");
      return parts.join(" · ");
    }
    case "output": {
      const mode = String(params.output_mode || "blender_import");
      if (mode === "convert_export") {
        const fmt = params.quad ? "FBX" : String(params.format || "GLTF");
        const parts = [fmt];
        if (params.flatten_bottom) parts.push("展平底部");
        if (params.quad) parts.push("四边面");
        return parts.join(" · ");
      }
      if (mode === "viewport_place") return "点选放入 3D 视口";
      return params.restore_transform ? "导入 Blender · 原位回填" : "直通 Blender 场景";
    }
    default:
      return null;
  }
}
