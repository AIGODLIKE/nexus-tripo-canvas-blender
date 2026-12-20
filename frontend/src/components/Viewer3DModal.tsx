/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Single-instance on-demand Three.js GLB viewer with strict WebGL disposal on close. */

import React, { useCallback, useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { Download, Grid2x2, Grid3X3, MousePointerClick, RotateCcw, X } from "lucide-react";
import { getAssetArrayBuffer } from "../bridge";
import type { AssetRecord } from "../types";

interface Viewer3DModalProps {
  asset: AssetRecord;
  onClose: () => void;
  onImportToBlender: (assetId: string, restoreTransform: boolean) => void;
  onBeginViewportPlace: (assetId: string, autoRestore: boolean) => void;
}

function disposeObject3D(root: THREE.Object3D): void {
  root.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (mesh.geometry) {
      mesh.geometry.dispose();
    }
    const materials = Array.isArray(mesh.material)
      ? mesh.material
      : mesh.material
        ? [mesh.material]
        : [];
    for (const mat of materials) {
      const std = mat as THREE.MeshStandardMaterial;
      const texKeys: Array<keyof THREE.MeshStandardMaterial> = [
        "map",
        "normalMap",
        "roughnessMap",
        "metalnessMap",
        "aoMap",
        "emissiveMap",
        "alphaMap",
      ];
      for (const k of texKeys) {
        const tex = std[k];
        if (tex && typeof (tex as THREE.Texture).dispose === "function") {
          (tex as THREE.Texture).dispose();
        }
      }
      mat.dispose();
    }
  });
}

function applyWireframeFlag(model: THREE.Object3D | null, enabled: boolean): void {
  if (!model) return;
  model.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    const mats = Array.isArray(mesh.material)
      ? mesh.material
      : mesh.material
        ? [mesh.material]
        : [];
    for (const m of mats) {
      if ("wireframe" in m) {
        (m as THREE.MeshStandardMaterial).wireframe = enabled;
      }
    }
  });
}

export const Viewer3DModal: React.FC<Viewer3DModalProps> = ({
  asset,
  onClose,
  onImportToBlender,
  onBeginViewportPlace,
}) => {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const modelRef = useRef<THREE.Object3D | null>(null);
  const gridRef = useRef<THREE.GridHelper | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);

  const [wireframe, setWireframe] = useState(false);
  const [showGrid, setShowGrid] = useState(true);
  const wireframeRef = useRef(wireframe);
  wireframeRef.current = wireframe;

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fitCamera = useCallback(() => {
    const model = modelRef.current;
    const camera = cameraRef.current;
    const controls = controlsRef.current;
    if (!model || !camera || !controls) return;
    const box = new THREE.Box3().setFromObject(model);
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const maxDim = Math.max(size.x, size.y, size.z, 0.2);
    const dist = maxDim * 1.9;
    camera.position.set(center.x + dist * 0.75, center.y + dist * 0.5, center.z + dist * 0.9);
    camera.near = Math.max(0.01, maxDim / 200);
    camera.far = Math.max(100, maxDim * 80);
    camera.updateProjectionMatrix();
    controls.target.copy(center);
    controls.update();
  }, []);

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;

    let disposed = false;
    let rafId = 0;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(
      45,
      Math.max(1, host.clientWidth) / Math.max(1, host.clientHeight),
      0.01,
      200,
    );
    camera.position.set(2.2, 1.5, 2.6);
    cameraRef.current = camera;

    const renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: "high-performance",
    });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(host.clientWidth, host.clientHeight);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.1;
    host.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controlsRef.current = controls;

    // Neutral obsidian dark-studio three-point lighting (no blue/purple cast).
    const hemi = new THREE.HemisphereLight(0xf4f4f6, 0x18181b, 1.25);
    scene.add(hemi);
    const keyLight = new THREE.DirectionalLight(0xffffff, 2.05);
    keyLight.position.set(4, 6, 5);
    scene.add(keyLight);
    const fillLight = new THREE.DirectionalLight(0xe4e4e7, 0.7);
    fillLight.position.set(3, 1, -4);
    scene.add(fillLight);
    const rimLight = new THREE.DirectionalLight(0xf5f5f7, 0.9);
    rimLight.position.set(-5, 3, -4);
    scene.add(rimLight);

    const grid = new THREE.GridHelper(6, 18, 0x383942, 0x1e1f24);
    grid.visible = showGrid;
    scene.add(grid);
    gridRef.current = grid;

    const resizeObserver = new ResizeObserver(() => {
      if (disposed || !host) return;
      const w = Math.max(1, host.clientWidth);
      const h = Math.max(1, host.clientHeight);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    });
    resizeObserver.observe(host);

    const animate = () => {
      if (disposed) return;
      rafId = requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    // Load GLB via Nexus Resource Bridge (zero external network fetches).
    setLoading(true);
    setError(null);
    getAssetArrayBuffer(asset.id, "main")
      .then((buffer) => {
        if (disposed) return;
        const loader = new GLTFLoader();
        loader.parse(
          buffer,
          "",
          (gltf) => {
            if (disposed) {
              disposeObject3D(gltf.scene);
              return;
            }
            const root = gltf.scene;
            const box = new THREE.Box3().setFromObject(root);
            const center = box.getCenter(new THREE.Vector3());
            root.position.set(-center.x, -box.min.y, -center.z);
            scene.add(root);
            modelRef.current = root;
            applyWireframeFlag(root, wireframeRef.current);
            fitCamera();
            setLoading(false);
          },
          (parseErr) => {
            if (!disposed) {
              setLoading(false);
              setError(
                `GLB 解析失败：${parseErr instanceof Error ? parseErr.message : String(parseErr)}`,
              );
            }
          },
        );
      })
      .catch((fetchErr) => {
        if (!disposed) {
          setLoading(false);
          setError(
            `加载模型失败：${fetchErr instanceof Error ? fetchErr.message : String(fetchErr)}`,
          );
        }
      });

    return () => {
      disposed = true;
      cancelAnimationFrame(rafId);
      resizeObserver.disconnect();
      controls.dispose();
      if (modelRef.current) {
        scene.remove(modelRef.current);
        disposeObject3D(modelRef.current);
        modelRef.current = null;
      }
      gridRef.current = null;
      disposeObject3D(scene);
      renderer.dispose();
      if (renderer.domElement.parentNode === host) {
        host.removeChild(renderer.domElement);
      }
      controlsRef.current = null;
      cameraRef.current = null;
    };
  }, [asset.id, fitCamera]);

  useEffect(() => {
    applyWireframeFlag(modelRef.current, wireframe);
  }, [wireframe]);

  useEffect(() => {
    if (gridRef.current) {
      gridRef.current.visible = showGrid;
    }
  }, [showGrid]);

  return (
    <div className="modal-backdrop" data-nexus-no-drag onClick={onClose}>
      <div className="viewer-card" onClick={(e) => e.stopPropagation()}>
        <div className="viewer-toolbar">
          <div className="viewer-title-group">
            <strong className="viewer-title">{asset.name}</strong>
            {asset.equivalentTriangles > 0 && (
              <span className="viewer-poly-chip tabular-nums">
                {asset.equivalentTriangles.toLocaleString()} 等效三角面
              </span>
            )}
          </div>
          <div className="viewer-actions">
            <button
              type="button"
              className={`btn btn-xs btn-pill ${wireframe ? "btn-pill-active" : ""}`}
              onClick={() => setWireframe((v) => !v)}
            >
              <Grid3X3 size={13} />
              <span>线框</span>
            </button>
            <button
              type="button"
              className={`btn btn-xs btn-pill ${showGrid ? "btn-pill-active" : ""}`}
              onClick={() => setShowGrid((v) => !v)}
            >
              <Grid2x2 size={13} />
              <span>网格</span>
            </button>
            <button type="button" className="btn btn-xs btn-pill" onClick={fitCamera}>
              <RotateCcw size={13} />
              <span>重置视角</span>
            </button>
            <span className="viewer-toolbar-sep" aria-hidden="true" />
            <button
              type="button"
              className="btn btn-xs btn-pill"
              onClick={() => onImportToBlender(asset.id, Boolean(asset.normalizeMeta))}
            >
              <Download size={13} />
              <span>进 Blender</span>
            </button>
            <button
              type="button"
              className="btn btn-xs btn-primary btn-pill"
              onClick={() => {
                onClose();
                onBeginViewportPlace(asset.id, false);
              }}
            >
              <MousePointerClick size={13} />
              <span>点选放入视口</span>
            </button>
            <button
              type="button"
              className="btn btn-xs btn-icon btn-circle"
              onClick={onClose}
              title="关闭 3D 预览 (Esc)"
              aria-label="关闭 3D 预览"
            >
              <X size={14} />
            </button>
          </div>
        </div>
        <div className="viewer-canvas-host" ref={hostRef}>
          {loading && <div className="viewer-overlay-msg">正在载入三维模型…</div>}
          {error && <div className="viewer-overlay-msg is-error">{error}</div>}
          <div className="viewer-orbit-hint">左键旋转 · 右键平移 · 滚轮缩放</div>
        </div>
      </div>
    </div>
  );
};
