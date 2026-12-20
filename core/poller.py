# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Background batch poller consolidating all active Tripo tasks via POST /v3/tasks/list."""

from __future__ import annotations

from dataclasses import dataclass, field
import threading
import time
from typing import Any, Callable

from ..providers.base import ServiceError, TripoProvider

TERMINAL_TASK_STATES = frozenset({"success", "failed", "cancelled", "banned", "expired"})
ACTIVE_TASK_STATES = frozenset({"queued", "running"})
MAX_UNKNOWN_STATUS_POLLS = 20


@dataclass
class _TaskWaiter:
    on_progress: Callable[[int, str], None] | None = None
    done_event: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] | None = None
    error: Exception | None = None


@dataclass
class _PendingTask:
    task_id: str
    provider: TripoProvider
    waiters: list[_TaskWaiter] = field(default_factory=list)
    miss_count: int = 0
    unknown_count: int = 0
    last_progress: int = -1
    last_status: str = ""


class BatchPoller:
    """Single background poller batching all active task IDs via POST /v3/tasks/list."""

    def __init__(self, poll_interval: float = 1.5, *, max_unknown_polls: int = MAX_UNKNOWN_STATUS_POLLS) -> None:
        self.poll_interval = max(0.005, float(poll_interval))
        self.max_unknown_polls = max(1, int(max_unknown_polls))
        self._lock = threading.Lock()
        self._pending: dict[tuple[int, str], _PendingTask] = {}
        self._wakeup = threading.Event()
        self._closed = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._closed.is_set():
                raise RuntimeError("调度器已关闭。")
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._loop,
                name="NexusTripoCanvasPoller",
                daemon=True,
            )
            self._thread.start()

    def close(self) -> None:
        self._closed.set()
        self._wakeup.set()
        with self._lock:
            pending = list(self._pending.values())
            self._pending.clear()
        err = RuntimeError("调度器已关闭。")
        for item in pending:
            for waiter in item.waiters:
                waiter.error = err
                waiter.done_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def watch(
        self,
        provider: TripoProvider,
        task_id: str,
        *,
        on_progress: Callable[[int, str], None] | None = None,
    ) -> _TaskWaiter:
        waiter = _TaskWaiter(on_progress=on_progress)
        key = (id(provider), task_id)
        with self._lock:
            if self._closed.is_set():
                raise RuntimeError("调度器已关闭。")
            existing = self._pending.get(key)
            if existing is not None:
                existing.waiters.append(waiter)
            else:
                self._pending[key] = _PendingTask(task_id=task_id, provider=provider, waiters=[waiter])
        self.start()
        self._wakeup.set()
        return waiter

    def wait_for(
        self,
        provider: TripoProvider,
        task_id: str,
        *,
        on_progress: Callable[[int, str], None] | None = None,
    ) -> dict[str, Any]:
        waiter = self.watch(provider, task_id, on_progress=on_progress)
        while not waiter.done_event.wait(timeout=0.25):
            if self._closed.is_set():
                raise RuntimeError("调度器已关闭。")
        if waiter.error is not None:
            raise waiter.error
        if waiter.result is None:
            if self._closed.is_set():
                raise RuntimeError("调度器已关闭。")
            raise ServiceError("未收到云端任务最终状态。")
        return waiter.result

    def _loop(self) -> None:
        transient_by_provider: dict[int, int] = {}
        while not self._closed.is_set():
            with self._lock:
                by_provider: dict[int, tuple[TripoProvider, list[_PendingTask]]] = {}
                for item in self._pending.values():
                    pid = id(item.provider)
                    if pid not in by_provider:
                        by_provider[pid] = (item.provider, [])
                    by_provider[pid][1].append(item)

            if not by_provider:
                transient_by_provider.clear()
                self._wakeup.wait(timeout=0.5)
                self._wakeup.clear()
                continue

            next_wait = self.poll_interval
            for pid, (provider, items) in by_provider.items():
                if self._closed.is_set():
                    break
                task_ids = [item.task_id for item in items]
                try:
                    # Pass max_retries=0 and stop_event=self._closed so 429 backoff stays interruptible
                    resp = provider.list_tasks(task_ids, max_retries=0, stop_event=self._closed)
                    transient_by_provider[pid] = 0
                except ServiceError as exc:
                    if exc.status == 429:
                        wait_s = exc.retry_after if exc.retry_after > 0 else 2.0
                        if exc.rate_limit_reset > 0:
                            wait_s = max(wait_s, exc.rate_limit_reset - time.time())
                        next_wait = max(next_wait, min(wait_s, 60.0))
                        continue
                    if exc.status in {408, 500, 502, 503, 504}:
                        fails = transient_by_provider.get(pid, 0) + 1
                        transient_by_provider[pid] = fails
                        if fails < 5:
                            next_wait = max(next_wait, min(2.0 * fails, 15.0))
                            continue
                    transient_by_provider.pop(pid, None)
                    self._fail_items(items, exc)
                    continue
                except Exception as exc:  # noqa: BLE001
                    fails = transient_by_provider.get(pid, 0) + 1
                    transient_by_provider[pid] = fails
                    if fails < 5:
                        next_wait = max(next_wait, min(2.0 * fails, 15.0))
                        continue
                    transient_by_provider.pop(pid, None)
                    self._fail_items(items, exc)
                    continue

                tasks_map = resp.get("tasks") if isinstance(resp, dict) else {}
                missed_set = set(resp.get("missed") or []) if isinstance(resp, dict) else set()

                for item in items:
                    data = tasks_map.get(item.task_id) if isinstance(tasks_map, dict) else None
                    if data is None:
                        if item.task_id in missed_set:
                            item.miss_count += 1
                            if item.miss_count >= 2:
                                self._fail_items(
                                    [item],
                                    ServiceError("云端未找到该任务编号，可能已过期或不属于当前密钥。"),
                                )
                        else:
                            item.unknown_count += 1
                            if item.unknown_count >= self.max_unknown_polls:
                                self._fail_items(
                                    [item],
                                    ServiceError("任务长时间未在轮询结果中返回，请凭任务编号核对云端进度。"),
                                )
                        continue

                    status = str(data.get("status") or "").strip().lower()
                    if status not in ACTIVE_TASK_STATES and status not in TERMINAL_TASK_STATES:
                        item.unknown_count += 1
                        if item.unknown_count >= self.max_unknown_polls:
                            self._fail_items(
                                [item],
                                ServiceError(f"任务长时间返回未知状态（{status or 'empty'}），请凭任务编号核对云端进度。"),
                            )
                        continue
                    item.unknown_count = 0
                    item.miss_count = 0

                    progress_raw = data.get("progress")
                    progress = (
                        int(progress_raw)
                        if isinstance(progress_raw, (int, float))
                        else (100 if status == "success" else 0)
                    )
                    progress = max(0, min(100, progress))

                    if progress != item.last_progress or status != item.last_status:
                        item.last_progress = progress
                        item.last_status = status
                        with self._lock:
                            callbacks = [w.on_progress for w in item.waiters if w.on_progress is not None]
                        for cb in callbacks:
                            try:
                                cb(progress, status)
                            except Exception:  # noqa: BLE001
                                pass

                    if status in TERMINAL_TASK_STATES:
                        self._complete_item(item, data)

            self._wakeup.wait(timeout=next_wait)
            self._wakeup.clear()

    def _complete_item(self, item: _PendingTask, data: dict[str, Any]) -> None:
        key = (id(item.provider), item.task_id)
        with self._lock:
            self._pending.pop(key, None)
            waiters = list(item.waiters)
        for waiter in waiters:
            waiter.result = data
            waiter.done_event.set()

    def _fail_items(self, items: list[_PendingTask], exc: Exception) -> None:
        waiters_to_notify: list[_TaskWaiter] = []
        with self._lock:
            for item in items:
                self._pending.pop((id(item.provider), item.task_id), None)
                waiters_to_notify.extend(item.waiters)
        for waiter in waiters_to_notify:
            waiter.error = exc
            waiter.done_event.set()
