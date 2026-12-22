<h1 align="center">Nexus Tripo Canvas</h1>

<p align="center">A node-based AI 3D workflow canvas embedded directly inside Blender.</p>

<p align="center">
  <sub>Blender 5.0+ &nbsp;·&nbsp; macOS (Apple Silicon) / Windows x64 &nbsp;·&nbsp; GPL-3.0</sub>
</p>

<p align="center">
  <a href="../README.md">简体中文</a> &nbsp;·&nbsp;
  <a href="使用.md">Usage &amp; Billing (中文)</a> &nbsp;·&nbsp;
  <a href="开发.md">Development &amp; Source</a> &nbsp;·&nbsp;
  <a href="../NOTICE.md">Licensing</a> &nbsp;·&nbsp;
  <a href="https://github.com/AIGODLIKE/nexus-tripo-canvas-blender/issues">Issues</a>
</p>

**Nexus Tripo Canvas** is an independent, open-source Blender 5+ extension built on [Nexus UI Web](https://github.com/AIGODLIKE/NexusUIWeb). It provides both a dedicated **Nexus Tripo Canvas** custom Node Editor and a resizable 3D Viewport floating canvas connected directly to Tripo OpenAPI v3—chaining image generation, multiview, 3D modeling, segmentation, retopology, texturing, rigging, and Blender viewport placement into reusable workflows.

> Note: The canvas UI is currently in Simplified Chinese.

## What You Can Do

- **Visual Node Workflows & Built-in Templates**: Connect 13 node types or start from 4 ready-made templates (game character pipeline, sketch to 3D print, segment & retexture, and Blender whitebox enhancement), with shareable workflow JSON import/export.
- **Control & Auto Modes with Credit Safeguards**: Pause at key checkpoints to pick the best candidate in Control mode, or review per-node credit estimates before running in Auto mode, with automatic task recovery if interrupted.
- **Two-Way Blender Viewport Integration**: Capture selected Blender meshes or viewport frames directly into the canvas, then click to place finished models or image boards back into the scene—keeping the canvas visible in side-by-side editor layouts, or auto-hiding and restoring it in floating mode.
- **Custom Node Editor & Floating Workspace**: Switch any Blender area to the dedicated **Nexus Tripo Canvas** editor for an edge-to-edge workspace, or open the centered rounded floating window from the 3D Viewport header; browse and import locally cached results even when offline.

## Quick Start

1. Download **`nexus_tripo_canvas-<version>.zip`** from [GitHub Releases](https://github.com/AIGODLIKE/nexus-tripo-canvas-blender/releases) (do not use GitHub's automatic source archive).
2. In Blender 5.0+, go to **Edit → Preferences → Get Extensions → Install from Disk…**, select the ZIP, and enable **Nexus Tripo Canvas**.
3. Switch any area's Editor Type menu to **Nexus Tripo Canvas** (or click the canvas icon in the top-right 3D Viewport header for the floating window). On first launch, follow the prompt to install the shared Nexus UI Web runtime if needed.
4. Enable online access in Blender preferences, then click **配置密钥** at the top-right of the canvas to enter your own Tripo OpenAPI key.

> For credential isolation, data handling, and platform verification records, see [Usage &amp; Billing](使用.md). To build the frontend or package from source, see [Development &amp; Source](开发.md).

## Notes & Licensing

- **Free software, bring your own API key**: No shared account or free credits are included. Obtain an OpenAPI key from [Tripo Developers (Global)](https://developers.tripo3d.ai/) or [China Mainland](https://developers.tripo3d.com/) (Tripo Studio web credits cannot be used for OpenAPI).
- **Independent community project**: Not an official Tripo or Blender product. All trademarks belong to their respective owners.
- **License**: Combined distribution under **GNU GPL 3.0 (`GPL-3.0-only`)**; embedded Nexus UI Web retains **Apache-2.0**. See [LICENSE](../LICENSE), [NOTICE.md](../NOTICE.md), [CONTRIBUTING.md](../CONTRIBUTING.md), and [SECURITY.md](../SECURITY.md).
