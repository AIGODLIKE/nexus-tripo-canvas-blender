# 参与维护

请先通过本仓库 [Issues](https://github.com/AIGODLIKE/nexus-tripo-canvas-blender/issues) 描述具体问题或拟改进的行为。反馈中请提供操作系统、Blender 版本、最小复现步骤与预期结果，切勿在公开讨论或截图中附带 API 密钥、系统凭据、私人模型或本机用户路径。扩展本身、Nexus UI Web 框架及 Tripo 官方服务的问题请分别提交至对应项目。

改动请围绕清晰、单一的目标，保留上游许可证、版权和来源声明。向本项目提交的原创代码与素材按 `GPL-3.0-only` 许可；贡献者须确认自身有权提交该内容。不要将真实 API 密钥、用户资产库、无授权素材或本机缓存加入仓库。

修改 `frontend/` 后请运行 `python3 tools/build_frontend.py` 重新编译并同步第三方许可和扩展清单。提交变更前请按 [开发与源码](docs/开发.md) 运行离线单元测试、`tools/test_release.py`、`tools/check_release.py` 与前端类型检查。请勿将未在目标平台实机验证过的内容标注为已通过。

---

Please open an issue first to discuss significant changes, include your OS, Blender version, and minimal reproduction steps, and never share credentials, private assets, or personal paths. Keep upstream license and attribution notices intact. Original contributions are licensed under `GPL-3.0-only` and must be material you have the right to submit. After editing `frontend/`, rebuild and sync bundled third-party licenses and `blender_manifest.toml` via `python3 tools/build_frontend.py`. Run `python3 -B tools/test_release.py`, `python3 -B tools/check_release.py`, `python3 -B -m unittest discover -s tests -p "test_*.py"`, and `npm run typecheck` before opening a pull request.
