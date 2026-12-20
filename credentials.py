# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""OS credential store and environment fallback for Tripo OpenAPI v3 keys."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import os
import subprocess
import sys

_SERVICE = "Nexus Tripo Canvas"
_ACCOUNT = "Tripo API"
_VALID_REGIONS = ("global", "cn")


@dataclass(frozen=True)
class Connection:
    """Tripo OpenAPI v3 connection credentials; secret is never exposed in repr."""

    region: str
    secret: str = field(repr=False)

    def __post_init__(self) -> None:
        if self.region not in _VALID_REGIONS:
            raise ValueError("不支持的站点区域，仅支持国际站（global）或中国大陆站（cn）。")
        if (
            not isinstance(self.secret, str)
            or not self.secret
            or not self.secret.isascii()
            or not self.secret.isprintable()
            or any(ch.isspace() for ch in self.secret)
        ):
            raise ValueError("请检查 API 密钥，不得包含空格或无效字符。")


def account_fingerprint(connection: Connection) -> str:
    """Return a non-reversible SHA-256 fingerprint identifying the region + key."""
    return hashlib.sha256(f"{connection.region}/{connection.secret}".encode("utf-8")).hexdigest()


def mask_secret(text: str, secret: str | None) -> str:
    """Redact any occurrence of the raw secret string from user-visible error text."""
    if not text or not secret:
        return text
    return text.replace(secret, "•••")


def _mac_item(command: str, *, value: bytes | None = None) -> bytes | None:
    args = ["/usr/bin/security", command, "-s", _SERVICE, "-a", _ACCOUNT]
    data: bytes | None = None
    if command == "find-generic-password":
        args.append("-w")
    elif value is not None:
        # Pass hex over stdin so the secret never appears in process argv.
        args = ["/usr/bin/security", "-i"]
        data = (
            f'add-generic-password -s "{_SERVICE}" -a "{_ACCOUNT}" -U -X '
            f"{value.hex()}\n"
        ).encode("ascii")
    result = subprocess.run(args, input=data, capture_output=True, check=False)
    if result.returncode == 44 and value is None:  # errSecItemNotFound
        return None
    if result.returncode != 0:
        raise OSError("无法访问登录钥匙串，请解锁后重试。")
    return result.stdout.rstrip(b"\n")


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes as wt

    class _Credential(ctypes.Structure):
        _fields_ = [
            ("flags", wt.DWORD),
            ("type", wt.DWORD),
            ("target", wt.LPWSTR),
            ("comment", wt.LPWSTR),
            ("last_written", wt.FILETIME),
            ("size", wt.DWORD),
            ("blob", ctypes.c_void_p),
            ("persist", wt.DWORD),
            ("attribute_count", wt.DWORD),
            ("attributes", ctypes.c_void_p),
            ("alias", wt.LPWSTR),
            ("username", wt.LPWSTR),
        ]

    _win = ctypes.WinDLL("Advapi32", use_last_error=True)
    _pointer = ctypes.POINTER(_Credential)
    _win.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(_pointer)]
    _win.CredWriteW.argtypes = [_pointer, wt.DWORD]
    _win.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
    _win.CredFree.argtypes = [ctypes.c_void_p]
    _win.CredFree.restype = None
    _GENERIC = 1
    _LOCAL_MACHINE = 2

    def _win_check(ok: int, *, allow_missing: bool = False) -> bool:
        if ok:
            return True
        if allow_missing and ctypes.get_last_error() == 1168:  # ERROR_NOT_FOUND
            return False
        raise OSError("无法访问 Windows 凭据管理器，请检查当前用户的凭据设置。")


def _decode_raw(value: bytes) -> Connection | None:
    if not value:
        return None
    raw = value.decode("utf-8").strip()
    if not raw:
        return None
    if raw.startswith("cn:"):
        secret = raw[3:].strip()
        return Connection("cn", secret) if secret else None
    return Connection("global", raw)


def load_saved() -> Connection | None:
    """Load credentials stored in the OS credential store (without env fallback)."""
    if sys.platform == "win32":
        entry = _pointer()
        if not _win_check(
            _win.CredReadW(_SERVICE, _GENERIC, 0, ctypes.byref(entry)),
            allow_missing=True,
        ):
            return None
        try:
            value = ctypes.string_at(entry.contents.blob, entry.contents.size)
        finally:
            _win.CredFree(entry)
    else:
        value = _mac_item("find-generic-password")
    if not value:
        return None
    return _decode_raw(value)


def load_env() -> Connection | None:
    """Load credentials from TRIPO_API_KEY / TRIPO_API_REGION environment variables."""
    secret = os.environ.get("TRIPO_API_KEY", "").strip()
    if not secret:
        return None
    region = os.environ.get("TRIPO_API_REGION", "").strip().lower() or "global"
    if region not in _VALID_REGIONS:
        return None
    try:
        return Connection(region, secret)
    except ValueError:
        return None


def load(*, allow_env: bool = True) -> Connection | None:
    """Load saved credentials from OS store, falling back to environment variables."""
    saved = load_saved()
    if saved is not None:
        return saved
    return load_env() if allow_env else None


def save(connection: Connection) -> None:
    """Persist credentials to the OS credential store."""
    if not isinstance(connection, Connection):
        raise ValueError("凭据对象无效。")
    payload = (("cn:" if connection.region == "cn" else "") + connection.secret).encode("utf-8")
    if sys.platform == "win32":
        buffer = ctypes.create_string_buffer(payload)
        entry = _Credential(
            type=_GENERIC,
            target=_SERVICE,
            size=len(payload),
            blob=ctypes.cast(buffer, ctypes.c_void_p),
            persist=_LOCAL_MACHINE,
            username=_ACCOUNT,
        )
        _win_check(_win.CredWriteW(ctypes.byref(entry), 0))
    else:
        _mac_item("add-generic-password", value=payload)


def forget() -> None:
    """Remove saved credentials from the OS credential store (idempotent)."""
    if sys.platform == "win32":
        _win_check(_win.CredDeleteW(_SERVICE, _GENERIC, 0), allow_missing=True)
    else:
        _mac_item("delete-generic-password")
