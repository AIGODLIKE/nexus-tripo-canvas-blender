/* SPDX-FileCopyrightText: 2026 ACGGIT */
/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/* Independent host fallback script: keeps window close working even if React fails to mount. */

(function () {
  window.__NEXUS_CANVAS_ASSETS = {
    brandIcon: "./canvas-header.png",
    covers: {
      game_character: "./covers/game_character.jpg",
      sketch_to_3d_print: "./covers/sketch_to_3d_print.jpg",
      segment_and_retexture: "./covers/segment_and_retexture.jpg",
      blender_whitebox_ai: "./covers/blender_whitebox_ai.jpg",
    },
  };

  var closeButton = document.getElementById("nexus-close-btn");
  if (!closeButton) {
    return;
  }
  closeButton.addEventListener("click", function () {
    if (typeof window.acquireNexusWebUI !== "function") {
      closeButton.title = "未连接到 Nexus UI Web 宿主";
      return;
    }
    var webui = window.acquireNexusWebUI();
    webui.window.close().catch(function (error) {
      closeButton.title = "关闭窗口失败：" + (error && error.message ? error.message : String(error));
    });
  });
})();
