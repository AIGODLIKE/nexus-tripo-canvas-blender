/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Typed bridge client for plugin.nexus_tripo_canvas.* actions, events, and Resource IO. */

import type {
  NexusImportEvent,
  NexusImportEventMeta,
  NexusResourceIO,
  NexusWebUI,
  WebUIEventHandle,
  WebUIJSONValue,
  WebUIResourceRef,
  WebUIResourceUploadBody,
} from "./types/nexus-webui";
import type {
  AssetResourceResponse,
  ConnectionSnapshot,
  FilePickedEventPayload,
  FileSavedEventPayload,
  RunUpdateEventPayload,
  ViewportPlaceDoneEventPayload,
} from "./types";

const ACTION_PREFIX = "plugin.nexus_tripo_canvas.";
const REQ_WIRE_MAX_ITEMS = 500;
const REQ_WIRE_MAX_DEPTH = 7;
const REQ_WIRE_MAX_BYTES = 18_000;

let _uidCounter = 0;

export function nextUid(prefix: string): string {
  _uidCounter += 1;
  const rand =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 8)
      : Math.random().toString(36).slice(2, 10);
  return `${prefix}_${_uidCounter}_${rand}`;
}

export async function extractImageBytesFallback(image: HTMLImageElement): Promise<ArrayBuffer> {
  const w = image.naturalWidth || image.width;
  const h = image.naturalHeight || image.height;
  if (!w || !h) {
    throw new Error("图片尚未解码完成，无法提取像素数据。");
  }
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    throw new Error("无法创建离屏画布提取图片数据。");
  }
  ctx.drawImage(image, 0, 0);
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"));
  if (!blob) {
    throw new Error("离屏画布导出 PNG 失败。");
  }
  return blob.arrayBuffer();
}

interface Envelope<T> {
  ok: boolean;
  data?: T;
  dataRef?: WebUIResourceRef;
  error?: string;
}

function jsonWireStats(value: unknown): { items: number; maxDepth: number; bytes: number } {
  let items = 0;
  let maxDepth = 0;
  const walk = (node: unknown, depth: number): void => {
    items += 1;
    if (depth > maxDepth) {
      maxDepth = depth;
    }
    if (Array.isArray(node)) {
      for (let i = 0; i < node.length; i += 1) {
        walk(node[i], depth + 1);
      }
    } else if (node !== null && typeof node === "object") {
      const vals = Object.values(node as Record<string, unknown>);
      for (let i = 0; i < vals.length; i += 1) {
        walk(vals[i], depth + 1);
      }
    }
  };
  walk(value, 0);
  const encoded = new TextEncoder().encode(JSON.stringify(value));
  return { items, maxDepth, bytes: encoded.byteLength };
}

async function unwrapEnvelope<T>(
  raw: unknown,
  webui: AttachedWebUI,
  timeoutMs: number,
  fallbackErr: string,
): Promise<T> {
  if (!raw || typeof raw !== "object") {
    throw new Error("宿主返回了无效的响应格式。");
  }
  const env = raw as Envelope<T>;
  if (!env.ok) {
    throw new Error(env.error || fallbackErr);
  }
  if (env.dataRef) {
    const buf = await webui.resource.arrayBuffer(env.dataRef, { timeoutMs });
    const text = new TextDecoder("utf-8").decode(buf);
    return JSON.parse(text) as T;
  }
  return env.data as T;
}

type AttachedWebUI = NexusWebUI & { resourceIO?: NexusResourceIO };

let _cachedWebUI: AttachedWebUI | null = null;
const _urlCache = new Map<string, { url: string; expiresAt: number }>();

export function hasNexusHost(): boolean {
  return typeof window !== "undefined" && typeof window.acquireNexusWebUI === "function";
}

export function getWebUI(): AttachedWebUI {
  if (_cachedWebUI) {
    return _cachedWebUI;
  }
  if (!hasNexusHost()) {
    throw new Error("当前页面未运行在 Blender Nexus UI Web 宿主环境中。");
  }
  const base = window.acquireNexusWebUI();
  if (typeof NexusResourceKit !== "undefined" && typeof NexusResourceKit.attach === "function") {
    _cachedWebUI = NexusResourceKit.attach(base);
  } else {
    _cachedWebUI = base as AttachedWebUI;
  }
  return _cachedWebUI;
}

export async function waitBridgeReady(): Promise<void> {
  if (!hasNexusHost()) {
    return;
  }
  const webui = getWebUI();
  await webui.ready();
}

export async function callAction<T>(
  action: string,
  payload: Record<string, unknown> = {},
  timeoutMs = 30000,
): Promise<T> {
  const webui = getWebUI();
  const fullName = `${ACTION_PREFIX}${action}`;
  const stats = jsonWireStats(payload);
  let raw: unknown;
  if (
    stats.items > REQ_WIRE_MAX_ITEMS ||
    stats.maxDepth > REQ_WIRE_MAX_DEPTH ||
    stats.bytes > REQ_WIRE_MAX_BYTES
  ) {
    const bytes = new TextEncoder().encode(JSON.stringify(payload));
    raw = await webui.action.callWithResource(
      fullName,
      {
        resource: bytes,
        mime: "application/json",
        params: { __payloadFromResource: true },
      },
      { timeoutMs },
    );
  } else {
    raw = await webui.action.call(fullName, payload as WebUIJSONValue, { timeoutMs });
  }
  return unwrapEnvelope<T>(raw, webui, timeoutMs, "操作执行失败。");
}

export async function callActionWithResource<T>(
  action: string,
  resource: WebUIResourceUploadBody,
  mime: string,
  params: Record<string, WebUIJSONValue>,
  timeoutMs = 60000,
): Promise<T> {
  const webui = getWebUI();
  const raw = await webui.action.callWithResource(
    `${ACTION_PREFIX}${action}`,
    { resource, mime, params },
    { timeoutMs },
  );
  return unwrapEnvelope<T>(raw, webui, timeoutMs, "资源上传失败。");
}

export async function getAssetUrl(assetId: string, slot = "preview"): Promise<string | null> {
  if (!assetId || !hasNexusHost()) {
    return null;
  }
  const cacheKey = `${assetId}:${slot}`;
  const now = Date.now() / 1000;
  const cached = _urlCache.get(cacheKey);
  if (cached && cached.expiresAt > now + 30) {
    return cached.url;
  }
  try {
    const info = await callAction<AssetResourceResponse>("get_asset_resource", { assetId, slot });
    const webui = getWebUI();
    const resolved = await webui.resource.url(info.ref);
    _urlCache.set(cacheKey, {
      url: resolved.url,
      expiresAt: resolved.expiresAtUnix || now + 300,
    });
    return resolved.url;
  } catch {
    return null;
  }
}

export async function getAssetArrayBuffer(assetId: string, slot = "main"): Promise<ArrayBuffer> {
  const info = await callAction<AssetResourceResponse>("get_asset_resource", { assetId, slot });
  const webui = getWebUI();
  return webui.resource.arrayBuffer(info.ref, { timeoutMs: 60000 });
}

export function clearAssetUrlCache(assetId?: string): void {
  if (!assetId) {
    _urlCache.clear();
    return;
  }
  for (const key of Array.from(_urlCache.keys())) {
    if (key.startsWith(`${assetId}:`)) {
      _urlCache.delete(key);
    }
  }
}

async function subscribeBridgeEvent<T>(
  eventName: string,
  handler: (payload: T) => void,
): Promise<WebUIEventHandle | null> {
  if (!hasNexusHost()) {
    return null;
  }
  const webui = getWebUI();
  return webui.event.on(`${ACTION_PREFIX}${eventName}`, (payload) => {
    if (payload && typeof payload === "object") {
      handler(payload as unknown as T);
    }
  });
}

export function subscribeRunUpdate(
  handler: (payload: RunUpdateEventPayload) => void,
): Promise<WebUIEventHandle | null> {
  return subscribeBridgeEvent("run_update", handler);
}

export function subscribeFilePicked(
  handler: (payload: FilePickedEventPayload) => void,
): Promise<WebUIEventHandle | null> {
  return subscribeBridgeEvent("file_picked", handler);
}

export function subscribeViewportPlaceDone(
  handler: (payload: ViewportPlaceDoneEventPayload) => void,
): Promise<WebUIEventHandle | null> {
  return subscribeBridgeEvent("viewport_place_done", handler);
}

export function subscribeConnectionUpdate(
  handler: (payload: ConnectionSnapshot) => void,
): Promise<WebUIEventHandle | null> {
  return subscribeBridgeEvent("connection_update", handler);
}

export function subscribeFileSaved(
  handler: (payload: FileSavedEventPayload) => void,
): Promise<WebUIEventHandle | null> {
  return subscribeBridgeEvent("file_saved", handler);
}

export async function subscribeHostImports(
  handler: (event: NexusImportEvent, meta: NexusImportEventMeta) => void,
): Promise<(() => void) | null> {
  if (!hasNexusHost()) {
    return null;
  }
  const webui = getWebUI();
  if (!webui.resourceIO) {
    return null;
  }
  const handle = await webui.resourceIO.onImport((event, meta) => {
    // Skip synthetic notifications emitted by pickFiles so we never double-handle.
    if (meta.subscriptionId === null) {
      return;
    }
    handler(event, meta);
  });
  return () => {
    void handle.release();
  };
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) {
    return "0 B";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  if (bytes < 1024 * 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}
