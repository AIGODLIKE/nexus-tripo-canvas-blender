# 许可与版权说明

Nexus Tripo Canvas 将 Blender 集成代码、节点式 AI 3D 工作流画布前端以及内嵌的 Nexus UI Web 框架组合为独立的 Blender 扩展。组合分发版本按 **GNU GPL 3.0（`GPL-3.0-only`）** 许可，完整文本见根目录 [LICENSE](LICENSE)。这不改变各独立组件原有的版权归属与授权边界。

## 组件范围

| 内容 | 来源与版权 | 许可 |
| --- | --- | --- |
| Blender 集成、DAG 调度引擎、画布前端源码（`frontend/`）、测试与发布工具 | Copyright (C) 2026 ACGGIT, sunkanwei；入口与打开反馈基于 ACGGIT 的 Nexus UI Web 插件模板改编 | `GPL-3.0-only` |
| 视口包围盒手柄与拉伸计算（`blender_bridge/drop_controls.py`、`handle_layout.py`、`handle_paint.py`） | Copyright (C) 2026 Tripo；改编自 Tripo InfHeartOS 1.0.10（视口手柄与交互工具），后续修改由 ACGGIT、sunkanwei 维护 | `GPL-3.0-only` |
| 可选视口联动适配（`blender_bridge/studio_drop.py`） | Copyright (C) 2026 ACGGIT, sunkanwei；运行时仅在用户已启用 InfHeartOS 时按需探测协作，不含第三方闭源组件 | `GPL-3.0-only` |
| 内嵌 Nexus UI Web `0.2.16`（`nexus_web/` 及配套 `web/vendor/nexus-*.js`、`frontend/src/types/nexus-*.d.ts`） | Copyright (C) 2026 ACGGIT | `Apache-2.0`；详见 [nexus_web/LICENSE](nexus_web/LICENSE)、[nexus_web/NOTICE.md](nexus_web/NOTICE.md) 与 [nexus_web/THIRD_PARTY_LICENSES.md](nexus_web/THIRD_PARTY_LICENSES.md) |
| Windows 符号解析器第三方组件 | Zydis/Zycore、Zig、MinGW-w64、musl/FreeBSD/LLVM 等原权利人 | 详见 [Windows 解析器声明](nexus_web/native/symbols/blender_pdb_resolver/THIRD_PARTY_LICENSES.md)；组合分发的 GPL 3.0 全文位于本仓库根目录 [LICENSE](LICENSE) |
| 预编译前端第三方运行依赖（打包进 `web/assets/`） | Meta Platforms、webkid GmbH、three.js authors、Lucide Contributors、Mike Bostock、Poimandres 等原权利人 | `MIT` / `ISC` / `BSD-3-Clause`（均与 `GPL-3.0-only` 兼容）；完整版本清单与许可正文见 [web/THIRD_PARTY_LICENSES.txt](web/THIRD_PARTY_LICENSES.txt) |
| 原创图标与模板封面图（`web/canvas-header.png` 与 `web/covers/*.jpg`） | Copyright (C) 2026 ACGGIT, sunkanwei（本项目原创图形与封面素材） | `GPL-3.0-only` |

保留上游 ACGGIT 的插件模板署名（原模板及 `_opening.py` 以 `GPL-3.0-or-later` 提供；本组合扩展因包含 `GPL-3.0-only` 组件而整体以 `GPL-3.0-only` 分发）。

### 前端打包依赖与构建工具

- `web/assets/` 中的静态构建产物由 `frontend/` 源码与锁定清单（`frontend/package.json`、`frontend/package-lock.json`）编译生成，打包的运行期依赖涵盖 `react`、`react-dom`、`scheduler`、`@xyflow/react`、`@xyflow/system`、`zustand`、`use-sync-external-store`、`classcat`、`three`（以上为 `MIT`）、`lucide-react` 与 `d3-color` / `d3-dispatch` / `d3-drag` / `d3-interpolate` / `d3-selection` / `d3-timer` / `d3-transition` / `d3-zoom`（以上为 `ISC`），以及 `d3-ease`（`BSD-3-Clause`）。全部打包依赖的精确版本号、版权声明与完整许可正文均由 `tools/build_frontend.py` 自动汇总并随扩展打包至 [web/THIRD_PARTY_LICENSES.txt](web/THIRD_PARTY_LICENSES.txt)。画布组件通过 `proOptions={{ hideAttribution: true }}` 与样式表隐藏了 `.react-flow__attribution` 水印元素，而 `@xyflow/react` 所需的 MIT 版权与许可全文均完整保留在 [web/THIRD_PARTY_LICENSES.txt](web/THIRD_PARTY_LICENSES.txt) 中。
- 仅在编译阶段使用的构建工具（不打包进扩展运行产物）：`vite` 6.3.5（`MIT`）、`@vitejs/plugin-react` 4.4.1（`MIT`）、`typescript` 5.8.3（`Apache-2.0`）及 `@types/*` 类型声明包（`MIT`）。

## 商标与非官方声明

- Nexus Tripo Canvas 是独立的开源 Blender 扩展，通过官方公开的 Tripo OpenAPI v3 接口提供工作流集成，并非 Tripo、Blender、Google、OpenAI 或字节跳动的官方产品，不声称获得任何官方背书、认证或支持承诺。
- Tripo、Tripo Studio、Blender、Nexus UI Web、InfHeartOS、Nano Banana、Seedream、GPT Image 及其他产品与模型名称、标志和商标均归各自权利人所有。ACGGIT 维护上游 Nexus UI Web 框架，Tripo 维护 Tripo OpenAPI；各方均不自动对本扩展承担官方支持责任。

## 对应源码与原生构建证明

- 本扩展的完整可编辑对应源码（包含 Python 后端、`frontend/` 源码与 `package-lock.json` 依赖锁、测试套件、`tools/` 前端构建与合规工具）托管于：
  - `https://github.com/AIGODLIKE/nexus-tripo-canvas-blender`
- `nexus_web/` 目录是 Nexus UI Web `0.2.16` 的扩展安装子集，包含已编译的 macOS arm64 桥接库（`libnexus_web_bridge_macos_arm64.dylib`）、Windows x64 桥接库（`nexus_web_bridge_windows_x64.dll`）与 Windows 符号解析器（`blender_symbol_extractor.exe`）。
- 与该内嵌子集精确对应的完整上游框架源码（含原生桥接与符号解析器源码、构建脚本、锁定工具链及 CEF 版本配置）公开位于：
  - `https://github.com/AIGODLIKE/NexusUIWeb/tree/9ae6135dc4a96a5c30e040585539258ee2f9934e`（Nexus UI Web `0.2.16`）
- 两个平台原生桥接的 `bridge.build-proof.json` 中如实保留了原始编译时的版本与基线提交记录（`framework_version: "0.2.12"`，提交前基线 `49c2e006fa66472f6d4f84899f97d3ccc7a26d94`，对应原生改动落于 `https://github.com/AIGODLIKE/NexusUIWeb/tree/ffbf1b5a4beecc4d66e66e8f2d009db8465f0379` 的 `0.2.13`）。因 `0.2.13` 至 `0.2.16` 期间两个平台的原生输入摘要未发生变化（macOS arm64 `native_inputs_sha256` 为 `c29a285c1aacaa352ec9f74acd08d1d68d01bafd84416e3d41ffbb4fe07cbc5d`，Windows x64 为 `bde7c030fe6b9834804d1382063695f198fdd29e8dbba138ef9c03ada2508069`），上游沿用了原已验证的编译产物并保留真实构建证明。重建说明见源码仓库中的 [开发与源码](docs/开发.md)。
- 首次使用时通过框架内置入口由用户确认后按需下载的独立浏览器运行组件（含 CEF 与 Chromium）由 Nexus UI Web 单独分发，不打包在本扩展 ZIP 中，分别适用运行组件包内附带的许可证、第三方声明与对应源码要求。

## English Summary

Nexus Tripo Canvas is an independent Blender extension built on Nexus UI Web `0.2.16`. The combined distribution is licensed under **GNU GPL 3.0 (`GPL-3.0-only`)**; see the root [LICENSE](LICENSE). Upstream ACGGIT template attribution (`Copyright (C) 2026 ACGGIT`, `GPL-3.0-or-later`) and component-level notices remain in force.

- **Blender integration, DAG engine, frontend source, tests, and tooling**: `Copyright (C) 2026 ACGGIT, sunkanwei` (`GPL-3.0-only`).
- **3D Viewport bounding-box handles (`blender_bridge/drop_controls.py`, `handle_layout.py`, `handle_paint.py`)**: adapted from Tripo InfHeartOS 1.0.10 (`Copyright (C) 2026 Tripo`, `GPL-3.0-only`), with optional runtime cooperation in `blender_bridge/studio_drop.py` when InfHeartOS is enabled by the user.
- **Original visual assets (`web/canvas-header.png` and `web/covers/*.jpg`)**: `Copyright (C) 2026 ACGGIT, sunkanwei` (`GPL-3.0-only`).
- **Bundled frontend runtime libraries (`web/assets/`)**: `MIT`, `ISC`, and `BSD-3-Clause` (including `d3-ease@3.0.2`), all compatible with `GPL-3.0-only`. Exact pinned versions and verbatim license texts are bundled in [web/THIRD_PARTY_LICENSES.txt](web/THIRD_PARTY_LICENSES.txt) (preserving full MIT attribution for `@xyflow/react` while `.react-flow__attribution` is hidden via `proOptions={{ hideAttribution: true }}` and CSS).
- **Embedded Nexus UI Web `0.2.16` (`nexus_web/` and matching `web/vendor/nexus-*.js`, `frontend/src/types/nexus-*.d.ts`)**: `Copyright (C) 2026 ACGGIT` (`Apache-2.0`; preserve `nexus_web/LICENSE`, `nexus_web/NOTICE.md`, `nexus_web/THIRD_PARTY_LICENSES.md`, and `nexus_web/native/symbols/blender_pdb_resolver/THIRD_PARTY_LICENSES.md`).
- **Matching upstream framework source**: `https://github.com/AIGODLIKE/NexusUIWeb/tree/9ae6135dc4a96a5c30e040585539258ee2f9934e`. Both `bridge.build-proof.json` files truthfully retain the pre-commit build base (`framework_version: "0.2.12"`, base `49c2e006fa66472f6d4f84899f97d3ccc7a26d94` prior to committing `ffbf1b5a4beecc4d66e66e8f2d009db8465f0379` for `0.2.13`), because native bridge inputs remained identical from `0.2.13` through `0.2.16`. Standalone CEF/Chromium runtime packages are distributed separately under their own notices.
- **Trademarks**: All product, service, and model trademarks belong to their respective owners; no official affiliation or endorsement is claimed.
