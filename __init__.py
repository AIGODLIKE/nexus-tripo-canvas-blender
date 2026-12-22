# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Nexus Tripo Canvas — Node-based AI 3D workflow canvas for Blender via Nexus UI Web."""

from __future__ import annotations

from pathlib import Path

import bpy
import bpy.utils.previews

from .blender_bridge.actions import register_bridge_actions
from .blender_bridge.drop_controls import CONTROL_CLASSES, cancel_active_stretch
from .blender_bridge.node_editor import (
    NODE_EDITOR_CLASSES,
    get_carrier,
    install_header_override,
    uninstall_header_override,
)
from .blender_bridge.operators import (
    OPERATOR_CLASSES,
    before_file_load,
    before_history,
    draw_header,
    set_host,
)
from .blender_bridge.runtime_host import PLUGIN_ID, WINDOW_KEY, CanvasHost
from .nexus_web import register_provider, unregister_provider

_ROOT = Path(__file__).parent
_host: CanvasHost | None = None

__all__ = ["PLUGIN_ID", "WINDOW_KEY", "register", "unregister"]


def register() -> None:
    global _host
    register_provider()
    _host = CanvasHost(
        package=__package__ or PLUGIN_ID,
        root=_ROOT,
        register_actions=register_bridge_actions,
    )
    icons = bpy.utils.previews.new()
    icon_path = _ROOT / "web" / "canvas-header.png"
    if icon_path.is_file():
        icons.load("canvas", str(icon_path), "IMAGE")
    _host.icons = icons
    set_host(_host)

    for cls in NODE_EDITOR_CLASSES:
        bpy.utils.register_class(cls)
    for cls in OPERATOR_CLASSES:
        bpy.utils.register_class(cls)
    for cls in CONTROL_CLASSES:
        bpy.utils.register_class(cls)
    bpy.app.handlers.load_pre.append(before_file_load)
    bpy.app.handlers.undo_pre.append(before_history)
    bpy.app.handlers.redo_pre.append(before_history)
    bpy.types.VIEW3D_HT_header.append(draw_header)
    install_header_override()
    get_carrier().attach(_host)


def unregister() -> None:
    global _host
    cancel_active_stretch()
    get_carrier().detach()
    uninstall_header_override()
    try:
        bpy.types.VIEW3D_HT_header.remove(draw_header)
    except ValueError:
        pass
    if before_file_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(before_file_load)
    if before_history in bpy.app.handlers.undo_pre:
        bpy.app.handlers.undo_pre.remove(before_history)
    if before_history in bpy.app.handlers.redo_pre:
        bpy.app.handlers.redo_pre.remove(before_history)
    for cls in reversed(CONTROL_CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
    for cls in reversed(OPERATOR_CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
    for cls in reversed(NODE_EDITOR_CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
    set_host(None)
    if _host is not None:
        _host.dispose()
        _host = None
    unregister_provider()
