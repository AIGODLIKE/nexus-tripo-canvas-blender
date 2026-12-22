/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */

import type { WebUIResourceRef } from "./types/nexus-webui";

export type PortType =
  | "text"
  | "image"
  | "multiview"
  | "model"
  | "parts_model"
  | "rigged_model";

export type NodeCategory = "input" | "image" | "model3d" | "process" | "output";

export type RunMode = "control" | "auto";

export interface NexusCanvasAssets {
  brandIcon?: string;
  covers?: Record<string, string>;
}

declare global {
  interface Window {
    __NEXUS_CANVAS_ASSETS?: NexusCanvasAssets;
  }
}

export interface PortSpec {
  id: string;
  label: string;
  type: PortType;
  accepts: PortType[];
  multiple: boolean;
  required: boolean;
}

export interface FieldOption {
  value: string | number;
  label: string;
}

export interface FieldSpec {
  key: string;
  label: string;
  kind: "select" | "bool" | "text" | "textarea" | "int";
  default: unknown;
  options?: FieldOption[];
  min?: number;
  max?: number;
  maxLength?: number;
  placeholder?: string;
}

export interface NodeSpec {
  type: string;
  label: string;
  shortLabel: string;
  description: string;
  category: NodeCategory;
  color: string;
  pool: string;
  checkpoint: boolean;
  inputs: PortSpec[];
  outputs: PortSpec[];
  fields: FieldSpec[];
}

export interface CompatibleNextNode {
  type: string;
  label: string;
  category: NodeCategory;
  color: string;
  targetPort: string;
  targetPortLabel: string;
}

export interface CatalogData {
  nodes: NodeSpec[];
  portTypes: PortType[];
  compatibleNext: Record<PortType, CompatibleNextNode[]>;
  checkpointTypes: string[];
}

export interface TemplateSummary {
  id: string;
  name: string;
  description: string;
  mode: RunMode;
  nodeCount: number;
  estimatedCredits: number;
}

export interface ProjectSummary {
  id: string;
  name: string;
  mode: RunMode;
  nodeCount: number;
  createdAt: number;
  updatedAt: number;
}

export interface GraphGroup {
  id: string;
  label: string;
  pos: { x: number; y: number };
  size: { w: number; h: number };
}

export interface GraphNode {
  id: string;
  type: string;
  pos: { x: number; y: number };
  params: Record<string, unknown>;
  groupId?: string;
}

export interface GraphEdge {
  id: string;
  srcNode: string;
  srcPort: string;
  dstNode: string;
  dstPort: string;
}

export interface WorkflowGraph {
  schema_version: string;
  groups: GraphGroup[];
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface ProjectRecord {
  id: string;
  name: string;
  mode: RunMode;
  graph: WorkflowGraph;
  createdAt: number;
  updatedAt: number;
}

export interface NormalizeMeta {
  scale: number;
  translation: [number, number, number];
}

export interface CandidateRecord {
  candidateId: string;
  index?: number;
  status: string;
  taskId?: string | null;
  assetId?: string | null;
  credits?: number;
  progress?: number;
  error?: string;
  normalizeMeta?: NormalizeMeta | null;
}

export type NodeRunStatus =
  | "idle"
  | "queued"
  | "running"
  | "checking"
  | "downloading"
  | "retargeting"
  | "succeeded"
  | "failed"
  | "cancelled";

export interface NodeRunRecord {
  id: string;
  runId: string;
  projectId: string;
  nodeId: string;
  nodeType: string;
  inputHash: string;
  status: NodeRunStatus;
  stage: string;
  taskId: string | null;
  precheckTaskId: string | null;
  retargetTaskId: string | null;
  progress: number;
  candidates: CandidateRecord[];
  selectedCandidateId: string | null;
  estimatedCredits: number;
  actualCredits: number;
  localAssetId: string | null;
  normalizeMeta: NormalizeMeta | null;
  outputMeta: Record<string, unknown>;
  error: string;
  accountId: string;
  createdAt: number;
  updatedAt: number;
}

export type RunStatus =
  | "idle"
  | "running"
  | "paused"
  | "stopping"
  | "stopped"
  | "succeeded"
  | "failed";

export interface RunRecord {
  id: string;
  projectId: string;
  mode: RunMode;
  status: RunStatus;
  targetNodeIds: string[];
  estimatedCredits: number;
  actualCredits: number;
  pausedNodeId: string | null;
  notice: string;
  error: string;
  createdAt: number;
  updatedAt: number;
}

export interface AssetRecord {
  id: string;
  projectId: string | null;
  kind: string;
  name: string;
  filePath: string;
  previewPath: string | null;
  extraFiles: Record<string, string>;
  mime: string;
  sizeBytes: number;
  triCount: number;
  quadCount: number;
  equivalentTriangles: number;
  width: number;
  height: number;
  sourceTaskId: string | null;
  segmentTaskId: string | null;
  rigType: string | null;
  rigModel: string | null;
  partNames: string[];
  normalizeMeta: NormalizeMeta | null;
  createdAt: number;
}

export interface ValidationIssue {
  nodeId: string | null;
  edgeId?: string | null;
  code: string;
  message: string;
}

export interface ValidationReport {
  ok: boolean;
  errors: ValidationIssue[];
  warnings: ValidationIssue[];
  order: string[];
  targetOrder: string[];
  nodeQuotes: Record<string, number>;
  pendingQuotes: Record<string, number>;
  totalCredits: number;
  fullGraphCredits: number;
  staleNodes: Record<string, boolean>;
  inputHashes: Record<string, string>;
}

export interface ConnectionSnapshot {
  connected: boolean;
  region: "global" | "cn" | null;
  source: "keychain" | "env" | null;
  online: boolean;
  balance: number | null;
  frozen: number | null;
  error: string;
}

export interface StorageStats {
  totalBytes: number;
  assetCount: number;
  projectBytes: number;
  unusedCandidateBytes: number;
  unusedCandidateCount: number;
}

export type WindowMode = "floating" | "editor";

export interface BootstrapData {
  catalog: CatalogData;
  templates: TemplateSummary[];
  projects: ProjectSummary[];
  connection: ConnectionSnapshot;
  storageStats: StorageStats;
  selectedObjects: string[];
  resumedNodeRunIds: string[];
  windowMode?: WindowMode;
}

export interface ProjectBundle {
  project: ProjectRecord;
  nodeStates: Record<string, NodeRunRecord>;
  latestRun: RunRecord | null;
  assets: Record<string, AssetRecord>;
  validation: ValidationReport;
  storageStats?: StorageStats;
}

export interface RunWorkflowResponse {
  started: boolean;
  needsConfirmation: boolean;
  mode?: RunMode;
  run?: RunRecord;
  estimatedCredits: number;
  balance: number | null;
  creditThreshold?: number;
  nodeQuotes?: Record<string, number>;
  warnings: ValidationIssue[];
}

export interface AssetResourceResponse {
  ref: WebUIResourceRef;
  mime: string;
  kind: string;
  assetId: string;
  slot: string;
  name: string;
}

export interface RunUpdateEventPayload {
  projectId: string;
  run: RunRecord | null;
  nodeRun: NodeRunRecord | null;
}

export interface FilePickedEventPayload {
  requestId: string;
  ok: boolean;
  cancelled: boolean;
  asset?: AssetRecord;
  error?: string;
}

export interface ViewportPlaceDoneEventPayload {
  ok: boolean;
  status: "placed" | "cancelled" | "error";
  assetId: string;
  objectNames?: string[];
  error?: string;
}

export interface FileSavedEventPayload {
  ok: boolean;
  cancelled: boolean;
  assetId: string;
  fileName?: string;
  error?: string;
}

export type ToastKind = "info" | "success" | "warning" | "error";

export interface ToastItem {
  id: string;
  kind: ToastKind;
  message: string;
}

export type PushToastFn = (kind: ToastKind, message: string) => void;
