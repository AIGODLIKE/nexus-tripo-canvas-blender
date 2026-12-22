# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Canvas runtime host managing Nexus plugin binding, main-thread event pump, and connection state."""

from __future__ import annotations

from collections import deque
from pathlib import Path
import threading
import time
from typing import Any, Callable

from .. import credentials
from ..core.graph import validate_graph
from ..core.runner import WorkflowRunner
from ..core.storage import CanvasStorage
from ..core.wire import sanitize_event_payload
from ..providers.openapi_v3 import OpenAPIv3Provider
from .viewport_place import ViewportPlacer

PLUGIN_ID = "nexus_tripo_canvas"
WINDOW_KEY = "main"
_CONNECTION_REFRESH_EVENT = "__internal_connection_snapshot__"


class CanvasHost:
    """Owns the add-on's lazy singletons, thread-safe main-thread event pump, and window lifecycle."""

    def __init__(self, *, package: str, root: Path, register_actions: Callable[[Any, CanvasHost], None]) -> None:
        self.package = package
        self.root = root
        self._register_actions = register_actions

        self.plugin: Any = None
        self.icons: Any = None
        self.storage: CanvasStorage | None = None
        self.runner: WorkflowRunner | None = None
        self.placer: ViewportPlacer | None = None
        self.opening: Any = None
        self.owner_view3d: tuple[int, int] | None = None
        self.window_mode: str = "floating"
        self._last_import_result: dict[str, Any] | None = None
        self._last_import_error: str | None = None

        self._event_lock = threading.Lock()
        self._event_queue: deque[tuple[str, dict[str, Any]]] = deque()
        self._event_timer_registered = False

        self._balance_lock = threading.Lock()
        self._balance_cache: dict[str, dict[str, Any]] = {}
        self._balance_refresh_ts: dict[str, float] = {}
        self._resumed_accounts: set[str] = set()
        self._disposed = False

    # ------------------------------------------------------------------
    # Lazy Singletons
    # ------------------------------------------------------------------

    def get_opening(self):
        if self.opening is None:
            from .._opening import OpeningFeedback

            self.opening = OpeningFeedback()
        return self.opening

    def get_storage(self) -> CanvasStorage:
        if self.storage is None:
            import bpy

            data_root = bpy.utils.extension_path_user(self.package, path="canvas_data", create=True)
            self.storage = CanvasStorage(data_root)
        return self.storage

    def get_runner(self) -> WorkflowRunner:
        if self.runner is None:
            self.runner = WorkflowRunner(self.get_storage(), on_event=self.enqueue_event)
        return self.runner

    def get_placer(self) -> ViewportPlacer:
        if self.placer is None:
            self.placer = ViewportPlacer(
                self.get_plugin,
                WINDOW_KEY,
                self.get_storage(),
                on_event=self.enqueue_event,
                find_view3d=self.find_view3d_context,
                get_window_mode=lambda: self.window_mode,
            )
        return self.placer

    def get_plugin(self):
        from ..nexus_web import bind

        if self.plugin is None or self.plugin.disposed:
            self.plugin = bind(PLUGIN_ID, root=Path(__file__).resolve().parent.parent)
            self._register_actions(self.plugin.bridge(), self)
        return self.plugin

    # ------------------------------------------------------------------
    # Window Helpers & View3D Context
    # ------------------------------------------------------------------

    def is_window_hidden(self) -> bool:
        if self.plugin is None or self.plugin.disposed:
            return False
        try:
            return bool(self.plugin.is_window_hidden(WINDOW_KEY))
        except Exception:  # noqa: BLE001
            return False

    def _resource_io_spec(self, web: Any) -> Any:
        return web.resource_io(
            imports=web.resource_imports(
                accept=(
                    "image/png",
                    "image/jpeg",
                    "image/webp",
                    "application/octet-stream",
                    "application/json",
                ),
                sources=("drop", "paste_files", "paste_image"),
                max_files=16,
                max_file_bytes=64 * 1024 * 1024,
                max_batch_bytes=64 * 1024 * 1024,
            )
        )

    def open_page(self, plugin):
        from ..nexus_web import web

        self.window_mode = "floating"
        spec = web.window(
            web.local_app("web/index.html"),
            title="Nexus Tripo Canvas",
            size=web.window_size((1600, 980), minimum=(760, 500), resizable=True, auto_fit=True),
            placement=web.window_placement("center"),
            transparent=True,
            resource_io=self._resource_io_spec(web),
        )
        return plugin.open_window(WINDOW_KEY, spec)

    def open_editor_page(self, plugin, *, window: Any = None, area: Any = None, region: Any = None):
        """Open the Canvas edge-to-edge inside a custom Nexus Tripo Canvas Node Editor area."""
        from ..nexus_web import web

        self.window_mode = "editor"
        spec = web.window(
            web.local_app("web/index.html"),
            title="Nexus Tripo Canvas",
            size=web.window_fill(avoid_side_panels=False),
            transparent=False,
            resource_io=self._resource_io_spec(web),
        )
        target = web.area_target(
            scope="current",
            area_type="NODE_EDITOR",
            tree_type="NexusTripoCanvasTree",
        )
        try:
            if window is not None and area is not None and region is not None:
                import bpy

                with bpy.context.temp_override(window=window, area=area, region=region):
                    result = plugin.open_window(WINDOW_KEY, spec, target=target)
            else:
                result = plugin.open_window(WINDOW_KEY, spec, target=target)
        except Exception:
            self.window_mode = "floating"
            raise
        if hasattr(result, "ok") and not result.ok:
            self.window_mode = "floating"
        return result

    def close_for_mode_switch(self) -> None:
        """Close the active canvas window and cancel active opening/placement cleanly before switching modes."""
        if self.opening is not None:
            self.opening.clear()
        if self.placer is not None:
            self.placer.cancel()
        if self.plugin is not None and not self.plugin.disposed:
            try:
                self.plugin.close_window(WINDOW_KEY)
            except Exception:  # noqa: BLE001
                pass
        self.window_mode = "floating"

    def find_view3d_context(self):
        """Find the owning 3D Viewport (or any active VIEW_3D) for safe temp_override."""
        import bpy

        if self.owner_view3d is not None:
            win_ptr, space_ptr = self.owner_view3d
            for win in bpy.context.window_manager.windows:
                if win.as_pointer() != win_ptr or win.screen is None:
                    continue
                for area in win.screen.areas:
                    if area.type == "VIEW_3D" and area.spaces.active.as_pointer() == space_ptr:
                        region = next((r for r in area.regions if r.type == "WINDOW"), None)
                        if region is not None:
                            return win, area, region
        for win in bpy.context.window_manager.windows:
            if win.screen is None:
                continue
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    region = next((r for r in area.regions if r.type == "WINDOW"), None)
                    if region is not None:
                        return win, area, region
        return None

    def selected_scene_object_names(self) -> list[str]:
        import bpy

        target = self.find_view3d_context()
        if target is None:
            return []
        win, area, region = target
        with bpy.context.temp_override(window=win, area=area, region=region):
            return [
                obj.name
                for obj in bpy.context.selected_objects
                if obj.type in {"MESH", "ARMATURE", "EMPTY"}
            ]

    def publish_rpc_json_bytes(self, key: str, raw_bytes: bytes) -> dict[str, Any]:
        """Publish oversized RPC JSON responses via Nexus Resource bytes for the main window."""
        return self.get_plugin().bridge().resource.bytes(
            key,
            data=raw_bytes,
            mime="application/json",
            kind="text",
            window_key=WINDOW_KEY,
            ttl_seconds=120,
        )

    # ------------------------------------------------------------------
    # Credentials, Balance Cache & Main-Thread Event Pump
    # ------------------------------------------------------------------

    @staticmethod
    def resolve_connection() -> tuple[credentials.Connection | None, str | None, str]:
        """Return (Connection | None, source ('keychain'|'env'|None), error_message)."""
        try:
            saved = credentials.load_saved()
            if saved is not None:
                return saved, "keychain", ""
        except (OSError, UnicodeError):
            return None, None, "无法读取系统钥匙串/凭据库，请解锁后重试。"
        except ValueError:
            return None, None, "本机凭据库中保存的 Tripo API 密钥格式无效，请重新保存或清除密钥。"
        env_conn = credentials.load_env()
        if env_conn is not None:
            return env_conn, "env", ""
        return None, None, ""

    def online_access_enabled(self) -> bool:
        import bpy

        return bool(bpy.app.online_access)

    def build_provider(self, *, require_online: bool = True) -> OpenAPIv3Provider:
        if require_online and not self.online_access_enabled():
            raise ValueError("Blender 当前处于离线模式，请先在系统偏好设置中允许联网。")
        conn, _, err = self.resolve_connection()
        if err:
            raise ValueError(err)
        if conn is None:
            raise ValueError("尚未配置 Tripo API 密钥，请先在右上角连接设置中保存密钥。")
        return OpenAPIv3Provider(conn)

    def set_balance_cache(self, account_id: str, *, balance: float | None, frozen: float | None, error: str = "") -> None:
        with self._balance_lock:
            self._balance_cache[account_id] = {"balance": balance, "frozen": frozen, "error": error}

    def clear_balance_cache(self, account_id: str | None = None) -> None:
        with self._balance_lock:
            if account_id is None:
                self._balance_cache.clear()
                self._balance_refresh_ts.clear()
            else:
                self._balance_cache.pop(account_id, None)

    def has_cached_balance(self, account_id: str) -> bool:
        with self._balance_lock:
            return account_id in self._balance_cache

    def mark_account_resumed(self, account_id: str) -> bool:
        """Return True the first time this account_id is marked resumed; False thereafter."""
        with self._balance_lock:
            if account_id in self._resumed_accounts:
                return False
            self._resumed_accounts.add(account_id)
            return True

    def clear_resumed_accounts(self) -> None:
        with self._balance_lock:
            self._resumed_accounts.clear()

    def connection_snapshot(self) -> dict[str, Any]:
        """Build connection status snapshot; must be called on Blender's main thread."""
        conn, source, err = self.resolve_connection()
        online = self.online_access_enabled()
        balance: float | None = None
        frozen: float | None = None
        if conn is not None:
            acct = credentials.account_fingerprint(conn)
            with self._balance_lock:
                cached = dict(self._balance_cache.get(acct) or {})
            if cached:
                balance = cached.get("balance")
                frozen = cached.get("frozen")
                if cached.get("error") and not err:
                    err = cached["error"]
        return {
            "connected": conn is not None,
            "region": conn.region if conn is not None else None,
            "source": source,
            "online": online,
            "balance": balance,
            "frozen": frozen,
            "error": err,
        }

    def schedule_balance_refresh(self, conn: credentials.Connection, *, min_interval: float = 3.0) -> None:
        """Refresh Tripo API balance off the main thread and push snapshot on the main thread when ready."""
        if not self.online_access_enabled():
            return
        acct = credentials.account_fingerprint(conn)
        now = time.monotonic()
        with self._balance_lock:
            if now - self._balance_refresh_ts.get(acct, 0.0) < min_interval:
                return
            self._balance_refresh_ts[acct] = now
        provider = OpenAPIv3Provider(conn)

        def _worker() -> None:
            try:
                bal = provider.get_balance()
                self.set_balance_cache(acct, balance=bal["balance"], frozen=bal["frozen"], error="")
            except Exception as exc:  # noqa: BLE001
                self.set_balance_cache(acct, balance=None, frozen=None, error=str(exc)[:240])
            # Defer connection_snapshot() construction onto Blender's main thread inside drain_events()
            self.enqueue_event(_CONNECTION_REFRESH_EVENT, {})

        threading.Thread(target=_worker, daemon=True, name="CanvasBalanceRefresh").start()

    def enqueue_event(self, name: str, payload: dict[str, Any]) -> None:
        """Thread-safe queue for pushing incremental Bridge events onto Blender's main thread."""
        with self._event_lock:
            if self._disposed:
                return
            self._event_queue.append((name, payload))
            need_timer = not self._event_timer_registered
            if need_timer:
                self._event_timer_registered = True
        if need_timer:
            try:
                import bpy

                bpy.app.timers.register(self.drain_events, first_interval=0.02)
            except (ImportError, RuntimeError):
                with self._event_lock:
                    self._event_timer_registered = False

    def drain_events(self) -> float | None:
        """Main-thread timer callback emitting queued events and triggering throttled balance refreshes."""
        batch: list[tuple[str, dict[str, Any]]] = []
        with self._event_lock:
            while self._event_queue:
                batch.append(self._event_queue.popleft())
            if not batch:
                self._event_timer_registered = False
                return None

        need_balance_refresh = False
        emit_connection_snapshot = False
        outgoing: list[tuple[str, dict[str, Any]]] = []

        for event_name, payload in batch:
            if event_name == _CONNECTION_REFRESH_EVENT:
                emit_connection_snapshot = True
                continue
            outgoing.append((event_name, payload))
            if event_name == f"plugin.{PLUGIN_ID}.run_update" and isinstance(payload, dict):
                nr = payload.get("nodeRun")
                if (
                    isinstance(nr, dict)
                    and nr.get("status") in {"succeeded", "failed"}
                    and float(nr.get("actualCredits") or 0) > 0
                ):
                    need_balance_refresh = True

        if emit_connection_snapshot:
            outgoing.append((f"plugin.{PLUGIN_ID}.connection_update", self.connection_snapshot()))

        if need_balance_refresh and self.online_access_enabled():
            conn, _, _ = self.resolve_connection()
            if conn is not None:
                self.schedule_balance_refresh(conn, min_interval=3.0)

        if self.plugin is not None and not self.plugin.disposed:
            bridge = self.plugin.bridge()
            for event_name, payload in outgoing:
                try:
                    safe_payload = sanitize_event_payload(event_name, payload)
                    bridge.event.emit(event_name, safe_payload)
                except Exception:  # noqa: BLE001
                    pass

        with self._event_lock:
            if self._event_queue:
                return 0.03
            self._event_timer_registered = False
            return None

    def project_bundle(self, project_id: str) -> dict[str, Any]:
        storage = self.get_storage()
        project = storage.get_project(project_id)
        node_states = storage.get_latest_node_states(project_id)
        assets = storage.list_project_assets(project_id)
        latest_run = storage.get_latest_run(project_id)
        validation = validate_graph(
            project["graph"],
            assets_by_id=assets,
            node_states=node_states,
            for_quote=True,
        )
        return {
            "project": project,
            "nodeStates": node_states,
            "latestRun": latest_run,
            "assets": assets,
            "validation": validation,
            "storageStats": storage.storage_stats(project_id),
        }

    def dispose(self) -> None:
        """Tear down timers, placer, runner, preview icons, and Nexus plugin before unregister_provider."""
        import bpy
        import bpy.utils.previews
        from .drop_controls import cancel_active_stretch

        cancel_active_stretch()
        with self._event_lock:
            self._disposed = True
            self._event_queue.clear()
            self._event_timer_registered = False
        if self.opening is not None:
            self.opening.clear()
        if self.placer is not None:
            self.placer.close()
            self.placer = None
        if bpy.app.timers.is_registered(self.drain_events):
            bpy.app.timers.unregister(self.drain_events)
        if self.runner is not None:
            self.runner.close()
            self.runner = None
        if self.icons is not None:
            bpy.utils.previews.remove(self.icons)
            self.icons = None
        if self.plugin is not None:
            self.plugin.dispose()
            self.plugin = None
        self.storage = None
        self.owner_view3d = None
        self.window_mode = "floating"
        self.clear_balance_cache()
        self.clear_resumed_accounts()
