# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Tripo OpenAPI v3 HTTPS transport client (presigned upload, batch polling, 429 backoff, atomic downloads)."""

from __future__ import annotations

from datetime import timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
import threading
import time
from typing import Any, Callable, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..core.media import IMAGE_EXTENSIONS, UPLOAD_MODEL_EXTENSIONS
from ..credentials import Connection, account_fingerprint, mask_secret
from .base import ServiceError, TripoProvider
from .constants import (
    ANIMATION_PRESETS,
    BASE_URLS,
    COMPLETE_V1,
    CONVERT_FORMATS,
    EXPORT_ORIENTATIONS,
    FBX_PRESETS,
    HD_H30,
    HD_H31,
    HD_MODELS,
    IMAGE_MODELS_I2I,
    IMAGE_MODELS_T2I,
    IMAGE_OUTPUT_FORMATS,
    IMAGE_RATIOS,
    IMAGE_TEMPLATES_I2I,
    IMAGE_TEMPLATES_T2I,
    RETIRED_3D_MODELS,
    RETIRED_IMAGE_MODELS,
    RETIRED_SEGMENT_MODELS,
    RETIRED_TEXTURE_MODELS,
    RETOPO_MODELS,
    RIG_SPECS,
    RIG_TYPES,
    RIG_V25,
    RIG_V30,
    SEGMENT_V2,
    SMART_MESH_MODELS,
    SMART_P1,
    SMART_P2,
    SMART_UV_MAX_TRIANGLES,
    TEXTURE_ALIGNMENTS,
    TEXTURE_QUALITIES,
    TEXTURE_V30,
    TEXTURE_V35,
    VARIANTS_ALLOWED,
    VIEWS,
    animation_presets_for_rig,
    max_image_inputs_for_model,
    parse_part_names,
    rig_model_for_type,
)
from .contracts import (
    build_multiview_inputs_payload,
    validate_and_build_node,
    validate_edit_multiview_prompts,
)

__all__ = [
    "ANIMATION_PRESETS",
    "BASE_URLS",
    "COMPLETE_V1",
    "CONVERT_FORMATS",
    "EXPORT_ORIENTATIONS",
    "FBX_PRESETS",
    "HD_H30",
    "HD_H31",
    "HD_MODELS",
    "IMAGE_MODELS_I2I",
    "IMAGE_MODELS_T2I",
    "IMAGE_OUTPUT_FORMATS",
    "IMAGE_RATIOS",
    "IMAGE_TEMPLATES_I2I",
    "IMAGE_TEMPLATES_T2I",
    "RETIRED_3D_MODELS",
    "RETIRED_IMAGE_MODELS",
    "RETIRED_SEGMENT_MODELS",
    "RETIRED_TEXTURE_MODELS",
    "RETOPO_MODELS",
    "RIG_SPECS",
    "RIG_TYPES",
    "RIG_V25",
    "RIG_V30",
    "SEGMENT_V2",
    "SMART_MESH_MODELS",
    "SMART_P1",
    "SMART_P2",
    "SMART_UV_MAX_TRIANGLES",
    "TEXTURE_ALIGNMENTS",
    "TEXTURE_QUALITIES",
    "TEXTURE_V30",
    "TEXTURE_V35",
    "VARIANTS_ALLOWED",
    "VIEWS",
    "NoRedirect",
    "OpenAPIv3Provider",
    "SecureDownload",
    "animation_presets_for_rig",
    "build_multiview_inputs_payload",
    "max_image_inputs_for_model",
    "parse_part_names",
    "require_https",
    "rig_model_for_type",
    "validate_and_build_node",
    "validate_edit_multiview_prompts",
]


class NoRedirect(HTTPRedirectHandler):
    """Block all HTTP redirects on authenticated API requests."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class SecureDownload(HTTPRedirectHandler):
    """Allow redirects on file downloads only when the target remains strict HTTPS."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require_https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def require_https(url: str) -> str:
    """Validate that a remote URL is strict HTTPS without embedded credentials."""
    if not isinstance(url, str) or not url:
        raise ServiceError("服务返回的文件地址无效。")
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ServiceError("服务返回的文件地址无效，仅允许安全的 HTTPS 地址。")
    return url


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_retry_after(headers: Any, now_fn: Callable[[], float]) -> float:
    """Parse RFC 9110 Retry-After header (delta-seconds or HTTP-date)."""
    if headers is None:
        return 0.0
    raw = headers.get("Retry-After")
    if raw is None:
        return 0.0
    text = str(raw).strip()
    if not text:
        return 0.0
    try:
        val = float(text)
        return val if val > 0 else 0.0
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = dt.timestamp() - now_fn()
        return delta if delta > 0 else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _parse_float_header(headers: Any, name: str) -> float:
    if headers is None:
        return 0.0
    raw = headers.get(name)
    if raw is None:
        return 0.0
    try:
        val = float(str(raw).strip())
        return val if val > 0 else 0.0
    except ValueError:
        return 0.0


class OpenAPIv3Provider(TripoProvider):
    """Official Tripo OpenAPI v3 client with strict HTTPS, presigned uploads, batch polling, and 429 backoff."""

    def __init__(
        self,
        connection: Connection,
        *,
        api_opener: Any = None,
        file_opener: Any = None,
        sleep_fn: Callable[[float], None] | None = None,
        now_fn: Callable[[], float] | None = None,
        default_retries: int = 4,
    ) -> None:
        if not isinstance(connection, Connection) or not connection.secret:
            raise ValueError("请先在本机配置 Tripo API 密钥。")
        self.connection = connection
        self.region = connection.region
        self.account_id = account_fingerprint(connection)
        self.base_url = BASE_URLS[connection.region]
        self._secret = connection.secret
        self.api = api_opener if api_opener is not None else build_opener(NoRedirect)
        self.files = file_opener if file_opener is not None else build_opener(SecureDownload)
        self._sleep_fn = sleep_fn or time.sleep
        self._now_fn = now_fn or time.time
        self.default_retries = max(0, int(default_retries))

    def _compute_backoff(
        self,
        attempt: int,
        retry_after: float,
        rate_limit_reset: float,
    ) -> float:
        if retry_after > 0:
            return min(retry_after, 120.0)
        if rate_limit_reset > 0:
            delta = rate_limit_reset - self._now_fn()
            return min(max(delta, 1.0), 120.0)
        return min(float(2 ** attempt), 32.0)

    def _wait(self, seconds: float, stop_event: threading.Event | None) -> bool:
        """Sleep for backoff duration; returns False if interrupted by stop_event."""
        if seconds <= 0:
            return True
        if stop_event is not None:
            return not stop_event.wait(seconds)
        self._sleep_fn(seconds)
        return True

    def _parse_http_error_body(self, raw_bytes: bytes) -> tuple[int, str]:
        try:
            err_obj = json.loads(raw_bytes)
        except (ValueError, TypeError):
            return 0, ""
        if not isinstance(err_obj, dict):
            return 0, ""
        api_code = _safe_int(err_obj.get("code"), 0)
        detail = str(err_obj.get("message") or "")
        return api_code, detail

    def request(
        self,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        max_retries: int | None = None,
        stop_event: threading.Event | None = None,
        timeout: float = 35.0,
    ) -> dict[str, Any]:
        """Execute an authenticated JSON API call with automatic 429 Retry-After/X-RateLimit-Reset backoff."""
        retries = self.default_retries if max_retries is None else max(0, int(max_retries))
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._secret}",
        }
        url = require_https(self.base_url + path)

        for attempt in range(retries + 1):
            req = Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
            try:
                with self.api.open(req, timeout=timeout) as response:
                    obj = json.load(response)
            except HTTPError as exc:
                with exc:
                    raw_bytes = exc.read(65536)
                    api_code, detail = self._parse_http_error_body(raw_bytes)
                    retry_after = _parse_retry_after(exc.headers, self._now_fn)
                    reset_ts = _parse_float_header(exc.headers, "X-RateLimit-Reset")

                    if exc.code == 429:
                        if attempt < retries:
                            wait_s = self._compute_backoff(attempt, retry_after, reset_ts)
                            if not self._wait(wait_s, stop_event):
                                raise ServiceError(
                                    "等待限流退避时任务已中止。",
                                    status=429,
                                    code=api_code,
                                    retry_after=retry_after,
                                    rate_limit_reset=reset_ts,
                                ) from None
                            continue
                        if api_code == 2000:
                            friendly = "同类并发任务已满，请等待当前任务完成后重试。"
                        else:
                            friendly = "API 请求过于频繁（429），请稍后再试。"
                        raise ServiceError(
                            f"Tripo 请求受限（429）：{friendly}",
                            status=429,
                            code=api_code,
                            retry_after=retry_after,
                            rate_limit_reset=reset_ts,
                        ) from None

                    safe_detail = mask_secret(detail, self._secret)[:320]
                    raise ServiceError(
                        f"Tripo 请求失败（HTTP {exc.code}）{('：' + safe_detail) if safe_detail else ''}",
                        status=exc.code,
                        code=api_code,
                        retry_after=retry_after,
                        rate_limit_reset=reset_ts,
                    ) from None
            except (URLError, TimeoutError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                safe_reason = mask_secret(str(reason), self._secret)[:240]
                raise ServiceError(f"连接 Tripo 服务失败或超时：{safe_reason}") from None
            except ValueError as exc:
                raise ServiceError(f"Tripo 返回了无法解析的 JSON 响应：{str(exc)[:160]}") from None

            if not isinstance(obj, dict) or obj.get("code") != 0 or not isinstance(obj.get("data"), dict):
                raw_msg = obj.get("message") if isinstance(obj, dict) else None
                api_code = _safe_int(obj.get("code"), 0) if isinstance(obj, dict) else 0
                safe_msg = mask_secret(str(raw_msg or "Tripo 返回了无法识别的响应。"), self._secret)[:320]
                raise ServiceError(safe_msg, code=api_code)
            return obj["data"]

        raise ServiceError("Tripo 请求重试次数已用尽。", status=429)

    def get_balance(self) -> dict[str, float]:
        data = self.request("/account/balance", max_retries=2)
        return {
            "balance": float(data.get("balance", 0.0)),
            "frozen": float(data.get("frozen", 0.0)),
        }

    def upload_file(self, path: Path | str) -> str:
        file_path = Path(path)
        if not file_path.is_file():
            raise ValueError("待上传的本地文件不存在。")
        suffix = file_path.suffix.lower()
        fmt = suffix.lstrip(".")
        if suffix in IMAGE_EXTENSIONS:
            max_mb = 20
        elif suffix in UPLOAD_MODEL_EXTENSIONS:
            max_mb = 150
        else:
            raise ValueError(f"不支持上传该文件格式：{suffix or '未知'}。")
        size = file_path.stat().st_size
        if size <= 0 or size > max_mb * 1024 * 1024:
            raise ValueError(f"上传文件大小须大于 0 且不超过 {max_mb} MB。")

        ticket = self.request("/files/presign", {"format": fmt})
        presigned_url = require_https(str(ticket.get("presigned_url") or ""))
        with file_path.open("rb") as stream:
            put_req = Request(
                presigned_url,
                data=stream,
                method="PUT",
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(size),
                },
            )
            try:
                with self.api.open(put_req, timeout=180):
                    pass
            except HTTPError as exc:
                with exc:
                    raise ServiceError(f"上传素材到存储服务失败（HTTP {exc.code}）。", status=exc.code) from None
            except (URLError, TimeoutError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                safe_reason = mask_secret(str(reason), self._secret)[:240]
                raise ServiceError(f"上传素材网络失败或超时：{safe_reason}") from None
        token = ticket.get("file_token")
        if not isinstance(token, str) or not token:
            raise ServiceError("预签名上传未返回有效的文件令牌。")
        return token

    def import_model(self, file_token_or_url: str) -> str:
        data = self.request("/models/import", {"input": file_token_or_url})
        task_id = data.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise ServiceError("模型导入未返回有效的任务编号。")
        return task_id

    def submit_task(self, endpoint: str, body: dict[str, Any]) -> str:
        data = self.request(endpoint, body)
        task_id = data.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise ServiceError("提交云端任务未返回有效的任务编号。")
        return task_id

    def get_task(self, task_id: str) -> dict[str, Any]:
        return self.request(f"/tasks/{task_id}")

    def list_tasks(
        self,
        task_ids: Sequence[str],
        *,
        max_retries: int | None = None,
        stop_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        unique_ids = list(dict.fromkeys(str(tid) for tid in task_ids if tid))
        merged_tasks: dict[str, Any] = {}
        merged_missed: list[str] = []
        for idx in range(0, len(unique_ids), 100):
            chunk = unique_ids[idx : idx + 100]
            data = self.request(
                "/tasks/list",
                {"task_ids": chunk},
                max_retries=max_retries,
                stop_event=stop_event,
            )
            tasks = data.get("tasks")
            if isinstance(tasks, dict):
                merged_tasks.update(tasks)
            missed = data.get("missed")
            if isinstance(missed, list):
                merged_missed.extend(str(m) for m in missed)
        return {"tasks": merged_tasks, "missed": merged_missed}

    def download_file(self, url: str, dest_path: Path | str) -> Path:
        target = Path(dest_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with self.files.open(require_https(url), timeout=90) as src:
                with NamedTemporaryFile(dir=target.parent, prefix=".partial-", delete=False) as dst:
                    temp_path = Path(dst.name)
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                size = temp_path.stat().st_size
                expected = src.headers.get("Content-Length") if src.headers else None
                expected_str = expected.strip() if isinstance(expected, str) else ""
                if size <= 0 or (expected_str.isdigit() and size != int(expected_str)):
                    raise ServiceError("下载的产物文件不完整，请重试接收。")
            os.replace(temp_path, target)
            temp_path = None
            return target
        except HTTPError as exc:
            with exc:
                raise ServiceError(f"下载云端产物失败（HTTP {exc.code}）。", status=exc.code) from None
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            safe_reason = mask_secret(str(reason), self._secret)[:240]
            raise ServiceError(f"下载云端产物网络失败或超时：{safe_reason}") from None
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
