# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Custom Blender Node Editor carrier hosting the full Nexus Tripo Canvas web app edge-to-edge."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

try:
    import bpy
except ImportError:  # pragma: no cover - offline pure-Python tests
    bpy = None  # type: ignore[assignment]

from ..nexus_web import WebErrorKind, WebOperationError

if TYPE_CHECKING:
    from .runtime_host import CanvasHost

NODE_TREE_ID = "NexusTripoCanvasTree"
NODE_TREE_LABEL = "Nexus Tripo Canvas"

_NodeTreeBase = bpy.types.NodeTree if bpy is not None else object
_OperatorBase = bpy.types.Operator if bpy is not None else object


class NEXUS_TRIPO_CANVAS_NT_tree(_NodeTreeBase):
    """Empty custom NodeTree shell registering 'Nexus Tripo Canvas' in Blender's Editor Type menu."""

    bl_idname = NODE_TREE_ID
    bl_label = NODE_TREE_LABEL
    bl_icon = "NODETREE"


def iter_canvas_editor_areas(window_manager: Any) -> list[tuple[Any, Any, Any, Any]]:
    """Return all live (window, area, region, space) tuples currently showing Nexus Tripo Canvas."""
    matches: list[tuple[Any, Any, Any, Any]] = []
    windows = getattr(window_manager, "windows", ()) if window_manager is not None else ()
    for win in windows:
        screen = getattr(win, "screen", None)
        if screen is None:
            continue
        for area in getattr(screen, "areas", ()):
            if getattr(area, "type", None) != "NODE_EDITOR":
                continue
            spaces = getattr(area, "spaces", None)
            space = getattr(spaces, "active", None) if spaces is not None else None
            if space is None or getattr(space, "tree_type", None) != NODE_TREE_ID:
                continue
            region = next(
                (r for r in getattr(area, "regions", ()) if getattr(r, "type", None) == "WINDOW"),
                None,
            )
            if region is not None:
                matches.append((win, area, region, space))
    return matches


def is_bound_editor_alive(
    bound: tuple[int, int, int] | None,
    window_manager: Any,
) -> tuple[str, tuple[int, int, int] | None]:
    """Classify the currently bound (win_ptr, area_ptr, space_ptr) against Blender's live layout.

    Returns ``(status, updated_bound)`` where ``status`` is one of:
    - ``"alive"``: the bound Node Editor is visible and still showing ``NODE_TREE_ID``.
    - ``"suspended"``: another Area in the same window is maximized via fullscreen; preserve session.
    - ``"gone"``: window closed, area closed/merged, workspace changed, or switched to another editor/tree.
    """
    if bound is None or window_manager is None:
        return "gone", None
    win_ptr, area_ptr, space_ptr = bound
    target_win = None
    for win in getattr(window_manager, "windows", ()):
        if win.as_pointer() == win_ptr:
            target_win = win
            break
    if target_win is None:
        return "gone", None

    screen = getattr(target_win, "screen", None)
    if screen is None:
        return "gone", None

    is_fullscreen = bool(getattr(screen, "show_fullscreen", False))
    for area in getattr(screen, "areas", ()):
        if getattr(area, "type", None) != "NODE_EDITOR":
            continue
        spaces = getattr(area, "spaces", None)
        space = getattr(spaces, "active", None) if spaces is not None else None
        if space is None or getattr(space, "tree_type", None) != NODE_TREE_ID:
            continue
        cur_area_ptr = area.as_pointer()
        cur_space_ptr = space.as_pointer()
        if cur_area_ptr == area_ptr or cur_space_ptr == space_ptr:
            return "alive", (win_ptr, cur_area_ptr, cur_space_ptr)

    if is_fullscreen:
        return "suspended", bound
    return "gone", None


def _space_has_unwanted_chrome(space: Any) -> bool:
    """Return True if native Node Editor sidebars or overlays are currently enabled on this space."""
    if bool(getattr(space, "show_region_ui", False)):
        return True
    if bool(getattr(space, "show_region_toolbar", False)):
        return True
    overlay = getattr(space, "overlay", None)
    if overlay is not None and bool(getattr(overlay, "show_overlays", False)):
        return True
    return False


def _read_space_chrome(space: Any) -> tuple[bool, bool, bool]:
    overlay = getattr(space, "overlay", None)
    return (
        bool(getattr(space, "show_region_ui", False)),
        bool(getattr(space, "show_region_toolbar", False)),
        bool(getattr(overlay, "show_overlays", False)) if overlay is not None else False,
    )


def _apply_space_chrome(space: Any, *, show_ui: bool, show_toolbar: bool, show_overlays: bool) -> bool:
    """Set Node Editor chrome visibility flags, returning True if any flag changed."""
    changed = False
    if hasattr(space, "show_region_ui") and bool(space.show_region_ui) != show_ui:
        space.show_region_ui = show_ui
        changed = True
    if hasattr(space, "show_region_toolbar") and bool(space.show_region_toolbar) != show_toolbar:
        space.show_region_toolbar = show_toolbar
        changed = True
    overlay = getattr(space, "overlay", None)
    if overlay is not None and hasattr(overlay, "show_overlays") and bool(overlay.show_overlays) != show_overlays:
        overlay.show_overlays = show_overlays
        changed = True
    return changed


class NodeEditorCarrier:
    """Manages auto-opening and auto-closing the embedded Canvas when areas enter/leave NODE_TREE_ID."""

    def __init__(self) -> None:
        self._host: CanvasHost | None = None
        self._draw_handle: Any = None
        self._timer_registered = False
        self._bound: tuple[int, int, int] | None = None
        self._hint_space_ptr: int | None = None
        self._suppressed_spaces: set[int] = set()
        self._failed_spaces: set[int] = set()
        self._saved_chrome: dict[int, tuple[bool, bool, bool]] = {}
        self.last_error: str = ""

    def is_hosting_area(self, window: Any, area: Any) -> bool:
        if self._bound is None or window is None or area is None:
            return False
        spaces = getattr(area, "spaces", None)
        space = getattr(spaces, "active", None) if spaces is not None else None
        space_ptr = space.as_pointer() if space is not None else -1
        win_ptr, area_ptr, bound_space_ptr = self._bound
        return window.as_pointer() == win_ptr and (
            area.as_pointer() == area_ptr or space_ptr == bound_space_ptr
        )

    def attach(self, host: CanvasHost) -> None:
        self.detach()
        self._host = host
        self._draw_handle = bpy.types.SpaceNodeEditor.draw_handler_add(
            self._on_node_editor_draw,
            (),
            "WINDOW",
            "POST_PIXEL",
        )

    def detach(self) -> None:
        if self._draw_handle is not None:
            try:
                bpy.types.SpaceNodeEditor.draw_handler_remove(self._draw_handle, "WINDOW")
            except (RuntimeError, ValueError):
                pass
            self._draw_handle = None
        if self._timer_registered and bpy.app.timers.is_registered(self._reconcile):
            try:
                bpy.app.timers.unregister(self._reconcile)
            except ValueError:
                pass
        self._timer_registered = False
        if bpy is not None:
            self._restore_chrome_for_spaces(set(self._saved_chrome.keys()), getattr(bpy.context, "window_manager", None))
        self._bound = None
        self._hint_space_ptr = None
        self._suppressed_spaces.clear()
        self._failed_spaces.clear()
        self._saved_chrome.clear()
        self.last_error = ""
        self._host = None

    def _suppress_native_chrome(self, area: Any, space: Any) -> None:
        """Force-hide Node Editor N-panel (Active Tool), T-toolbar, and overlays while in NODE_TREE_ID."""
        space_ptr = space.as_pointer()
        if space_ptr not in self._saved_chrome:
            self._saved_chrome[space_ptr] = _read_space_chrome(space)
        if _apply_space_chrome(space, show_ui=False, show_toolbar=False, show_overlays=False):
            tag_redraw = getattr(area, "tag_redraw", None)
            if callable(tag_redraw):
                tag_redraw()

    def _restore_chrome_for_spaces(self, space_ptrs: set[int], window_manager: Any) -> None:
        """Restore saved N-panel/T-toolbar/overlay flags once a SpaceNodeEditor leaves NODE_TREE_ID."""
        if not space_ptrs:
            return
        if window_manager is not None:
            for win in getattr(window_manager, "windows", ()):
                screen = getattr(win, "screen", None)
                if screen is None:
                    continue
                for area in getattr(screen, "areas", ()):
                    for sp in getattr(area, "spaces", ()):
                        if getattr(sp, "type", None) != "NODE_EDITOR":
                            continue
                        ptr = sp.as_pointer()
                        if ptr not in space_ptrs or ptr not in self._saved_chrome:
                            continue
                        show_ui, show_toolbar, show_overlays = self._saved_chrome[ptr]
                        if _apply_space_chrome(
                            sp,
                            show_ui=show_ui,
                            show_toolbar=show_toolbar,
                            show_overlays=show_overlays,
                        ):
                            tag_redraw = getattr(area, "tag_redraw", None)
                            if callable(tag_redraw):
                                tag_redraw()
        for ptr in space_ptrs:
            self._saved_chrome.pop(ptr, None)

    def suppress_live_editors(self) -> None:
        """Suppress auto-reopen for currently visible Canvas Node Editor areas (e.g. switching to floating)."""
        wm = getattr(bpy.context, "window_manager", None) if bpy is not None else None
        self._bound = None
        self.last_error = ""
        for _win, area, _region, space in iter_canvas_editor_areas(wm):
            self._suppressed_spaces.add(space.as_pointer())
            tag_redraw = getattr(area, "tag_redraw", None)
            if callable(tag_redraw):
                tag_redraw()

    def on_file_load(self) -> None:
        """Reset carrier state before a new .blend file loads; newly loaded Canvas areas will auto-open."""
        host = self._host
        if host is not None and host.window_mode == "editor":
            host.close_for_mode_switch()
        self._bound = None
        self._hint_space_ptr = None
        self._suppressed_spaces.clear()
        self._failed_spaces.clear()
        self._saved_chrome.clear()
        self.last_error = ""

    def activate_area(self, window: Any, area: Any, region: Any) -> tuple[bool, str]:
        """Explicitly attach the embedded Canvas to the given Node Editor area."""
        host = self._host
        if host is None or window is None or area is None or region is None:
            return False, "Nexus Tripo Canvas 扩展尚未初始化。"
        spaces = getattr(area, "spaces", None)
        space = getattr(spaces, "active", None) if spaces is not None else None
        if getattr(area, "type", None) != "NODE_EDITOR" or getattr(space, "tree_type", None) != NODE_TREE_ID:
            return False, "当前区域不是 Nexus Tripo Canvas 节点编辑器。"

        space_ptr = space.as_pointer()
        self._suppress_native_chrome(area, space)
        self._suppressed_spaces.discard(space_ptr)
        self._failed_spaces.discard(space_ptr)
        self._hint_space_ptr = space_ptr

        # Close any currently open canvas (floating or another editor area) before opening here
        host.close_for_mode_switch()
        self._bound = None

        ok, detail = self._open_in_area(host, window, area, region, space)
        if ok:
            self._schedule_reconcile(delay=0.25)
        return ok, detail

    def _on_node_editor_draw(self) -> None:
        """Ultra-lightweight draw callback detecting when an area enters or leaves NexusTripoCanvasTree."""
        if self._host is None:
            return
        space = getattr(bpy.context, "space_data", None)
        if space is None:
            return
        space_ptr = space.as_pointer()
        if getattr(space, "tree_type", None) != NODE_TREE_ID:
            # If a previously tracked Canvas space switched to another NodeTree while the timer was idle,
            # schedule an immediate reconcile to restore its saved sidebars and prune stale state.
            if (
                space_ptr in self._saved_chrome
                or space_ptr in self._suppressed_spaces
                or space_ptr in self._failed_spaces
            ):
                self._schedule_reconcile(delay=0.0)
            return
        win = getattr(bpy.context, "window", None)
        area = getattr(bpy.context, "area", None)
        if _space_has_unwanted_chrome(space):
            self._schedule_reconcile(delay=0.0)
        if self.is_hosting_area(win, area):
            return
        if space_ptr in self._suppressed_spaces or space_ptr in self._failed_spaces:
            return
        if self._bound is not None:
            return
        self._hint_space_ptr = space_ptr
        self._schedule_reconcile(delay=0.02)

    def _schedule_reconcile(self, *, delay: float) -> None:
        if self._host is None:
            return
        if self._timer_registered and bpy.app.timers.is_registered(self._reconcile):
            if delay > 0.0:
                return
            try:
                bpy.app.timers.unregister(self._reconcile)
            except ValueError:
                pass
        self._timer_registered = True
        bpy.app.timers.register(self._reconcile, first_interval=delay)

    def _record_open_failure(self, area: Any, space_ptr: int, message: str, hint: str = "") -> tuple[bool, str]:
        detail = message or "打开画布编辑器失败"
        if hint:
            detail = f"{detail}（{hint}）"
        self._failed_spaces.add(space_ptr)
        self.last_error = detail
        tag_redraw = getattr(area, "tag_redraw", None)
        if callable(tag_redraw):
            tag_redraw()
        return False, detail

    def _open_in_area(
        self,
        host: CanvasHost,
        window: Any,
        area: Any,
        region: Any,
        space: Any,
    ) -> tuple[bool, str]:
        space_ptr = space.as_pointer()
        try:
            plugin = host.get_plugin()
            result = host.open_editor_page(plugin, window=window, area=area, region=region)
        except WebOperationError as exc:
            return self._record_open_failure(area, space_ptr, exc.info.message or "", exc.info.hint or "")
        except (RuntimeError, OSError, ValueError) as exc:
            return self._record_open_failure(area, space_ptr, str(exc))

        if not result.ok:
            return self._record_open_failure(area, space_ptr, result.message or "", result.hint or "")

        self._bound = (window.as_pointer(), area.as_pointer(), space_ptr)
        self._failed_spaces.discard(space_ptr)
        self.last_error = ""
        tag_redraw = getattr(area, "tag_redraw", None)
        if callable(tag_redraw):
            tag_redraw()
        return True, ""

    def _is_embedded_session_still_open(self, host: CanvasHost) -> bool:
        plugin = host.plugin
        if plugin is None or plugin.disposed:
            return False
        try:
            from .runtime_host import WINDOW_KEY

            state = plugin.browser(WINDOW_KEY).state()
            return getattr(state, "status", None) not in {None, "closed"}
        except WebOperationError as exc:
            if exc.kind == WebErrorKind.NOT_FOUND:
                return False
            return True
        except Exception:  # noqa: BLE001
            return True

    def _reconcile(self) -> float | None:
        """Main-thread reconciler keeping the embedded Canvas synced with live Node Editor areas."""
        host = self._host
        if host is None:
            self._timer_registered = False
            return None

        wm = getattr(bpy.context, "window_manager", None)
        live = iter_canvas_editor_areas(wm)
        live_space_ptrs = {space.as_pointer() for _w, _a, _r, space in live}
        any_fullscreen = any(
            bool(getattr(getattr(win, "screen", None), "show_fullscreen", False))
            for win in (getattr(wm, "windows", ()) if wm is not None else ())
        )

        # Keep native sidebars (Active Tool / T-toolbar) and overlays hidden for every live Canvas area
        for _w, live_area, _r, live_space in live:
            self._suppress_native_chrome(live_area, live_space)

        # While another area is temporarily maximized (Ctrl+Space), Blender detaches non-maximized areas
        # from screen.areas; skip restoring/pruning until fullscreen ends so saved chrome & flags survive.
        if not any_fullscreen:
            left_spaces = set(self._saved_chrome.keys()) - live_space_ptrs
            if left_spaces:
                self._restore_chrome_for_spaces(left_spaces, wm)
            self._suppressed_spaces.intersection_update(live_space_ptrs)
            self._failed_spaces.intersection_update(live_space_ptrs)

        if self._bound is not None:
            status, updated_bound = is_bound_editor_alive(self._bound, wm)
            if status == "alive":
                self._bound = updated_bound
                if host.window_mode != "editor" or not self._is_embedded_session_still_open(host):
                    # Session was closed externally or switched away; do not auto-reopen until re-entered
                    if updated_bound is not None:
                        self._suppressed_spaces.add(updated_bound[2])
                    self._bound = None
                    if host.window_mode == "editor":
                        host.window_mode = "floating"
                    self._timer_registered = False
                    return None
                return 0.25
            if status == "suspended":
                return 0.25
            # Bound area switched away to another editor/tree, merged, or workspace changed -> close!
            host.close_for_mode_switch()
            self._bound = None

        # Not currently bound in editor mode: open in the first eligible live Canvas Node Editor area
        candidates = [
            item
            for item in live
            if item[3].as_pointer() not in self._suppressed_spaces
            and item[3].as_pointer() not in self._failed_spaces
        ]
        if not candidates:
            self._timer_registered = False
            return None

        chosen = candidates[0]
        if self._hint_space_ptr is not None:
            for item in candidates:
                if item[3].as_pointer() == self._hint_space_ptr:
                    chosen = item
                    break
        self._hint_space_ptr = None

        host.close_for_mode_switch()
        ok, _ = self._open_in_area(host, chosen[0], chosen[1], chosen[2], chosen[3])
        if ok:
            return 0.25
        self._timer_registered = False
        return None


_carrier = NodeEditorCarrier()


def get_carrier() -> NodeEditorCarrier:
    return _carrier


class NEXUS_TRIPO_CANVAS_OT_activate_editor_area(_OperatorBase):
    """Show or retry the embedded Nexus Tripo Canvas inside this Node Editor area."""

    bl_idname = "nexus_tripo_canvas.activate_editor_area"
    bl_label = "在此显示画布"
    bl_description = "在当前 Nexus Tripo Canvas 节点编辑器区域中铺满显示画布"

    @classmethod
    def poll(cls, context: Any) -> bool:
        area = getattr(context, "area", None)
        space = getattr(context, "space_data", None)
        return (
            area is not None
            and area.type == "NODE_EDITOR"
            and space is not None
            and getattr(space, "tree_type", None) == NODE_TREE_ID
        )

    def execute(self, context: Any) -> set[str]:
        region = next((r for r in context.area.regions if r.type == "WINDOW"), None)
        if region is None:
            self.report({"ERROR"}, "当前编辑器没有可用的主绘制区域。")
            return {"CANCELLED"}
        ok, detail = _carrier.activate_area(context.window, context.area, region)
        if not ok:
            self.report({"ERROR"}, detail or "无法在当前节点编辑器打开画布。")
            return {"CANCELLED"}
        return {"FINISHED"}


_orig_node_header_draw: Any = None
_wrapped_node_header_draw: Any = None


def draw_node_editor_header(header: Any, context: Any) -> None:
    """Draw only the Editor Type switcher (plus activate/retry when canvas is not hosted here)."""
    space = getattr(context, "space_data", None)
    if space is not None and _space_has_unwanted_chrome(space):
        _carrier._schedule_reconcile(delay=0.0)
    layout = header.layout
    layout.template_header()
    if _carrier.is_hosting_area(getattr(context, "window", None), getattr(context, "area", None)):
        return
    label = "重试打开画布" if _carrier.last_error else "在此显示画布"
    layout.separator()
    layout.operator(
        NEXUS_TRIPO_CANVAS_OT_activate_editor_area.bl_idname,
        text=label,
        icon="NODETREE",
    )


def install_header_override() -> None:
    """Scope NODE_HT_header so NODE_TREE_ID shows only the Editor Type switcher without native node chrome."""
    global _orig_node_header_draw, _wrapped_node_header_draw
    if bpy is None:
        return
    header_cls = getattr(bpy.types, "NODE_HT_header", None)
    if header_cls is None or _wrapped_node_header_draw is not None:
        return

    # Initialize Blender's dynamic draw list first so subsequent third-party append/prepend calls
    # share the exact same _draw_funcs list without clobbering our wrapper.
    draw_funcs = header_cls._dyn_ui_initialize()
    prev_draw = header_cls.draw

    def _scoped_node_header_draw(self: Any, context: Any) -> None:
        space = getattr(context, "space_data", None)
        if (
            _wrapped_node_header_draw is _scoped_node_header_draw
            and space is not None
            and getattr(space, "tree_type", None) == NODE_TREE_ID
        ):
            draw_node_editor_header(self, context)
            return
        prev_draw(self, context)

    _scoped_node_header_draw._draw_funcs = draw_funcs  # type: ignore[attr-defined]
    _orig_node_header_draw = prev_draw
    _wrapped_node_header_draw = _scoped_node_header_draw
    header_cls.draw = _scoped_node_header_draw


def uninstall_header_override() -> None:
    """Restore NODE_HT_header.draw cleanly while preserving all third-party appended callbacks."""
    global _orig_node_header_draw, _wrapped_node_header_draw
    wrapped = _wrapped_node_header_draw
    orig = _orig_node_header_draw
    _orig_node_header_draw = None
    _wrapped_node_header_draw = None
    if bpy is None:
        return
    header_cls = getattr(bpy.types, "NODE_HT_header", None)
    if header_cls is not None and wrapped is not None and orig is not None:
        if getattr(header_cls, "draw", None) is wrapped:
            header_cls.draw = orig


NODE_EDITOR_CLASSES = (
    NEXUS_TRIPO_CANVAS_NT_tree,
    NEXUS_TRIPO_CANVAS_OT_activate_editor_area,
)
