# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-or-later
# Modified 2026 by sunkanwei: localized UI feedback strings to Simplified Chinese.

"""Give the sidebar a redraw before opening a potentially slow web window."""

import bpy

from .nexus_web import WebErrorKind, WebOperationError


class OpeningFeedback:
    def __init__(self):
        self._timer = None
        self._queued = False
        self._area = None
        self.message = ""
        self.failed = False

    def _redraw(self):
        try:
            if self._area:
                self._area.tag_redraw()
        except ReferenceError:
            pass  # The originating screen may have been closed.

    def clear(self):
        if self._timer and bpy.app.timers.is_registered(self._timer):
            bpy.app.timers.unregister(self._timer)
        self._finish()

    def _finish(self, error=""):
        self.message = error
        self.failed = bool(error)
        self._queued = False
        self._timer = None
        self._redraw()
        self._area = None

    def cancel_queued(self):
        if self._queued:
            self.clear()
            return True
        return False

    def start(self, context, open_page, browser):
        self.clear()
        window, area, region = context.window, context.area, context.region
        area_type = area.type
        self._area = area
        self._queued = True
        self.message = "正在打开画布…"
        self._redraw()

        def tick():
            inspecting_state = False
            try:
                if self._queued:
                    self._queued = False
                    # Restore the original Blender window and editor for placement.
                    if window not in list(bpy.context.window_manager.windows) or area not in list(window.screen.areas):
                        self._finish()
                        return None
                    if area.type != area_type or region not in list(area.regions):
                        self._finish()
                        return None
                    with bpy.context.temp_override(window=window, area=area, region=region):
                        result = open_page()
                    if not result.ok:
                        self._finish(" ".join(filter(None, (result.message or "无法打开画布窗口", result.hint))))
                        return None
                inspecting_state = True
                state = browser.state()
                if state.status == "error":
                    self._finish(" ".join(filter(None, (state.message or "画布页面加载失败", state.hint))))
                elif state.status == "opening" or (state.status == "running" and state.loading):
                    return 0.15
                else:
                    self._finish()
            except WebOperationError as exc:
                if inspecting_state and exc.kind == WebErrorKind.NOT_FOUND:
                    self._finish()  # The page can close its own window between polls.
                else:
                    self._finish(" ".join(filter(None, (exc.info.message or str(exc), exc.info.hint))))
            except (RuntimeError, ReferenceError) as exc:
                self._finish(str(exc))
            return None

        self._timer = tick
        bpy.app.timers.register(tick, first_interval=0.08)
