<h1 align="center">Nexus Tripo Canvas</h1>

<p align="center">在 Blender 里用节点式画布编排你的 AI 3D 创作全流程。</p>

<p align="center">
  <sub>Blender 5.0+ &nbsp;·&nbsp; macOS（Apple 芯片） / Windows x64 &nbsp;·&nbsp; GPL-3.0</sub>
</p>

<p align="center">
  <a href="docs/English.md">English</a> &nbsp;·&nbsp;
  <a href="docs/使用.md">使用与计费说明</a> &nbsp;·&nbsp;
  <a href="docs/开发.md">开发与源码</a> &nbsp;·&nbsp;
  <a href="NOTICE.md">许可声明</a> &nbsp;·&nbsp;
  <a href="https://github.com/AIGODLIKE/nexus-tripo-canvas-blender/issues">问题反馈</a>
</p>

**Nexus Tripo Canvas** 是一个基于 [Nexus UI Web](https://github.com/AIGODLIKE/NexusUIWeb) 打造的开源 Blender 独立扩展。它提供独立的 **Nexus Tripo Canvas** 自定义节点编辑器与 3D 视口悬浮画布两种使用方式，直连 Tripo 官方 API，帮你把生图、多视图、建模、拆件重拓扑、贴图动画到放回 Blender 场景串成一条可复用的流水线。

## 能帮你做什么

- **连线搭工作流，开箱即用**：提供 13 类节点与 4 套内置模板（游戏角色全流程、草图到 3D 打印、拆件换材、Blender 白模 AI 赋能），支持导入导出工作流模板方便复用和分享。
- **控制 / 自动双模式省积分**：控制模式会在关键步骤自动暂停，让你挑完满意候选再往下跑；自动模式执行前自动估算总积分并弹出明细确认，意外中断后还能续接原任务防重复扣费。
- **与 Blender 场景双向联动**：可以直接抓取场景白模或当前 3D 视口画面送进画布，生成完成后点击放置，在 3D 视口里实时预览旋转落点，放好后用包围盒手柄微调；分屏并排编辑时画布保持常显，悬浮窗模式下自动收起并支持随时一键恢复。
- **独立节点编辑器 + 悬浮画布双形态**：既可以在任意分屏左上角的编辑器类型菜单中直接切换到 **Nexus Tripo Canvas** 铺满工作区，也可以从 3D 视口顶栏打开居中圆角悬浮大窗；离线时依然能浏览、预览并导入本机已保存的历史作品。

## 快速开始

1. 前往 [GitHub Releases](https://github.com/AIGODLIKE/nexus-tripo-canvas-blender/releases) 下载最新版本的 **`nexus_tripo_canvas-<版本号>.zip`**（请勿使用 GitHub 自动生成的源码压缩包）。
2. 打开 Blender 5.0+，进入 **编辑 → 偏好设置 → 获取扩展**，点击右上角菜单选择 **从磁盘安装…**，选中 ZIP 并启用 **Nexus Tripo Canvas**。
3. 在任意分屏左上角 **编辑器类型** 菜单中切换到 **Nexus Tripo Canvas**（或点击 3D 视口右上角顶栏的画布图标打开悬浮窗）；若首次使用提示缺少共享浏览器运行组件，按界面引导一键安装即可。
4. 在 Blender 偏好设置开启联网后，点击画布右上角 **配置密钥**，填入你自己的 Tripo OpenAPI 密钥即可开始运行。

> 详细凭据隔离、联网与数据流向、已验证平台范围见 [使用与计费说明](docs/使用.md)；前端编译与源码打包见 [开发与源码](docs/开发.md)。

## 使用须知与开源协议

- **软件免费，云端费用自理**：本扩展免费开源，不提供共享账号或免费额度，需自备 [Tripo 国际站](https://developers.tripo3d.ai/) 或 [中国大陆站](https://developers.tripo3d.com/) 的 OpenAPI 密钥（网页端会员积分不能用于 API）。
- **独立开源项目**：本项目并非 Tripo 或 Blender 官方产品，相关品牌与模型名称归各自权利人所有。
- **开源许可**：组合分发采用 **GNU GPL 3.0（`GPL-3.0-only`）**，内嵌的 Nexus UI Web 框架保留 **Apache-2.0** 许可，详见 [LICENSE](LICENSE)、[NOTICE.md](NOTICE.md)、[CONTRIBUTING.md](CONTRIBUTING.md) 与 [SECURITY.md](SECURITY.md)。
