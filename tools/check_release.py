# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Audit controlled source files before packaging or public open-source release."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]

_ALLOWED_ROOT_FILES = frozenset(
    {
        ".gitattributes",
        ".gitignore",
        "CONTRIBUTING.md",
        "LICENSE",
        "NOTICE.md",
        "README.md",
        "SECURITY.md",
        "blender_manifest.toml",
    }
)
_ALLOWED_TOP_DIRS = frozenset(
    {
        ".github",
        "blender_bridge",
        "core",
        "docs",
        "frontend",
        "nexus_web",
        "providers",
        "tests",
        "tools",
        "web",
    }
)
_BLOCKED_PATH_PARTS = frozenset(
    {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        ".ruff_cache",
        ".pytest_cache",
        ".vite",
        "canvas_data",
    }
)
_BLOCKED_SUFFIXES = frozenset(
    {
        ".key",
        ".pem",
        ".pyc",
        ".pyo",
        ".log",
        ".zip",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".tsbuildinfo",
    }
)
_REQUIRED_FILES = (
    ".gitattributes",
    ".gitignore",
    "LICENSE",
    "NOTICE.md",
    "README.md",
    "docs/English.md",
    "docs/开发.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "web/THIRD_PARTY_LICENSES.txt",
    "nexus_web/LICENSE",
    "nexus_web/NOTICE.md",
    "nexus_web/THIRD_PARTY_LICENSES.md",
    "nexus_web/native/symbols/blender_pdb_resolver/THIRD_PARTY_LICENSES.md",
    "nexus_web/native/symbols/blender_pdb_resolver/blender_symbol_extractor.exe",
)

SECRET = re.compile(
    b"-----"
    b"BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
    rb"|\b(?:gh[pousr]_[A-Za-z0-9]{30,}"
    rb"|github_pat_[A-Za-z0-9_]{30,}"
    rb"|glpat-[A-Za-z0-9_-]{18,}"
    rb"|sk-proj-[A-Za-z0-9_-]{24,}"
    rb"|sk-ant-[A-Za-z0-9_-]{24,}"
    rb"|tsk_[A-Za-z0-9_-]{20,}"
    rb"|LTAI[A-Za-z0-9]{12,})\b"
)
PERSONAL_PATH_PATTERNS = (
    ("macOS user path", re.compile(rb"/Users/[A-Za-z0-9._-]+")),
    ("Linux user path", re.compile(rb"/home/[A-Za-z0-9._-]+")),
    ("Windows user path", re.compile(rb"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+")),
)


def controlled_files(root: Path, *, include_untracked: bool = False) -> list[str]:
    if (root / ".git").exists():
        cmd = ["git", "-C", str(root), "ls-files", "-z"]
        if include_untracked:
            cmd = ["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard", "-z"]
        raw = subprocess.check_output(cmd).decode("utf-8")
        return sorted({name for name in raw.split("\0") if name})
    return sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if (path.is_file() or path.is_symlink())
        and not any(part in _BLOCKED_PATH_PARTS for part in path.relative_to(root).parts)
        and path.name != ".DS_Store"
    )


def private_path(name: str) -> bool:
    if not name or "\\" in name:
        return True
    path = PurePosixPath(name)
    if not path.parts or path.is_absolute() or ".." in path.parts:
        return True
    if any(part in _BLOCKED_PATH_PARTS for part in path.parts):
        return True
    if path.name in {".DS_Store", ".env"}:
        return True
    if path.name.startswith(".env.") and path.name != ".env.example":
        return True
    if path.suffix.lower() in _BLOCKED_SUFFIXES:
        return True
    if len(path.parts) == 1:
        if path.name in _ALLOWED_ROOT_FILES or path.suffix == ".py":
            return False
        return True
    return path.parts[0] not in _ALLOWED_TOP_DIRS


def file_errors(root: Path, names: list[str]) -> list[str]:
    errors: list[str] = []
    resolved_root = root.resolve()
    for name in names:
        path = root / name
        if private_path(name):
            errors.append(f"Private or disallowed distribution path: {name}")
            continue
        if any(
            parent.is_symlink()
            for parent in (path, *path.parents)
            if parent.is_relative_to(root)
        ) or not path.resolve().is_relative_to(resolved_root):
            errors.append(f"Linked or external distribution path: {name}")
            continue
        if not path.is_file():
            errors.append(f"Missing distribution file: {name}")
            continue
        stat = path.stat()
        if stat.st_size > 100 * 1024 * 1024:
            errors.append(f"File exceeds ordinary GitHub file limit: {name}")
            continue
        if os.name != "nt" and (stat.st_mode & 0o444) != 0o444:
            errors.append(f"File is not world-readable ({oct(stat.st_mode & 0o777)}): {name}")
        data = path.read_bytes()
        if b"\0" not in data[:8192]:
            if SECRET.search(data):
                errors.append(
                    f"Possible private credential; inspect locally without publishing its value: {name}"
                )
            for label, pattern in PERSONAL_PATH_PATTERNS:
                if pattern.search(data):
                    errors.append(f"Disallowed {label} in distribution file: {name}")
    if os.name != "nt":
        for top in sorted(_ALLOWED_TOP_DIRS):
            d = root / top
            if d.is_dir() and (d.stat().st_mode & 0o555) != 0o555:
                errors.append(f"Directory is not world-traversable ({oct(d.stat().st_mode & 0o777)}): {top}")
    return errors


def _check_framework_identity(root: Path, manifest: dict[str, object]) -> list[str]:
    errors: list[str] = []
    validator_path = root / "nexus_web/identity/build_validation.py"
    if not validator_path.is_file():
        return ["Missing embedded framework build validator: nexus_web/identity/build_validation.py"]
    spec = importlib.util.spec_from_file_location("_nexus_canvas_build_val", validator_path)
    if spec is None or spec.loader is None:
        return ["Cannot load embedded framework build validator"]
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        fw_paths = module.framework_paths(manifest)
        module.check_delivery(root / "nexus_web", fw_paths)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"Embedded nexus_web build-identity check failed: {exc}")
    finally:
        sys.modules.pop(spec.name, None)

    preload_path = root / "nexus_web/identity/preload_resources.json"
    if not preload_path.is_file():
        errors.append("Missing nexus_web/identity/preload_resources.json")
    else:
        preload = json.loads(preload_path.read_text(encoding="utf-8"))
        for entry in preload.get("resources", []):
            res_file = root / "nexus_web" / entry["path"]
            if not res_file.is_file():
                errors.append(f"Missing preload resource: nexus_web/{entry['path']}")
                continue
            raw = res_file.read_bytes()
            if len(raw) != entry["byte_length"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                errors.append(f"Preload resource digest mismatch: nexus_web/{entry['path']}")

    for platform_dir in ("nexus_web/bundles/macos/arm64", "nexus_web/bundles/windows/x64"):
        bridge_meta = root / platform_dir / "bridge.json"
        proof_meta = root / platform_dir / "bridge.build-proof.json"
        if not bridge_meta.is_file() or not proof_meta.is_file():
            errors.append(f"Missing native bridge metadata under {platform_dir}")
            continue
        bridge = json.loads(bridge_meta.read_text(encoding="utf-8"))
        proof = json.loads(proof_meta.read_text(encoding="utf-8"))
        binary = root / platform_dir / bridge["bridge_filename"]
        if not binary.is_file():
            errors.append(f"Missing native bridge binary: {platform_dir}/{bridge['bridge_filename']}")
            continue
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        if digest != bridge.get("sha256"):
            errors.append(f"Bridge digest mismatch against bridge.json: {platform_dir}")
        expected_proof_sha = proof.get("sha256") or proof.get("artifacts", {}).get(bridge["bridge_filename"])
        if digest != expected_proof_sha:
            errors.append(f"Bridge digest mismatch against bridge.build-proof.json: {platform_dir}")

    return errors


def _check_web_vendor_and_licenses(root: Path) -> list[str]:
    errors: list[str] = []
    vendor_dir = root / "web/vendor"
    websdk_dir = root / "nexus_web/websdk"
    if vendor_dir.is_dir():
        for script in sorted(vendor_dir.glob("nexus-*.js")):
            upstream = websdk_dir / script.name
            if not upstream.is_file():
                errors.append(f"web/vendor script has no matching nexus_web/websdk file: {script.name}")
            elif script.read_bytes() != upstream.read_bytes():
                errors.append(f"web/vendor/{script.name} differs from nexus_web/websdk/{script.name}")

    lic_path = root / "web/THIRD_PARTY_LICENSES.txt"
    lock_path = root / "frontend/package-lock.json"
    if not lic_path.is_file():
        errors.append("Missing bundled third-party licenses file: web/THIRD_PARTY_LICENSES.txt")
        return errors
    lic_text = lic_path.read_text(encoding="utf-8", errors="replace")
    for required_spdx in ("MIT", "ISC", "BSD-3-Clause"):
        if required_spdx not in lic_text:
            errors.append(f"web/THIRD_PARTY_LICENSES.txt missing expected license identifier: {required_spdx}")
    if lock_path.is_file():
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        for key, meta in sorted(lock.get("packages", {}).items()):
            if not key.startswith("node_modules/") or meta.get("dev") or meta.get("devOptional"):
                continue
            name = key.split("node_modules/", 1)[1]
            if name.startswith("@types/"):
                continue
            version = str(meta.get("version") or "")
            marker = f"{name}@{version}"
            if marker not in lic_text:
                errors.append(f"web/THIRD_PARTY_LICENSES.txt omits bundled runtime dependency: {marker}")
    return errors


def release_errors(root: Path, names: list[str] | None = None, *, include_untracked: bool = False) -> list[str]:
    names = controlled_files(root, include_untracked=include_untracked) if names is None else names
    name_set = set(names)
    errors = file_errors(root, names)

    manifest_path = root / "blender_manifest.toml"
    if not manifest_path.is_file():
        return [*errors, "Missing blender_manifest.toml"]
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("id") != "nexus_tripo_canvas":
        errors.append(f"Unexpected extension id in blender_manifest.toml: {manifest.get('id')!r}")
    if manifest.get("maintainer") != "ACGGIT":
        errors.append(f"Unexpected maintainer in blender_manifest.toml: {manifest.get('maintainer')!r}")
    if manifest.get("website") != "https://github.com/AIGODLIKE/nexus-tripo-canvas-blender":
        errors.append(f"Unexpected website in blender_manifest.toml: {manifest.get('website')!r}")
    if manifest.get("license") != ["SPDX:GPL-3.0-only"]:
        errors.append("Combined distribution must declare SPDX:GPL-3.0-only in blender_manifest.toml")

    runtime = manifest.get("build", {}).get("paths", [])
    if len(runtime) != len(set(runtime)):
        errors.append("Duplicate entries in blender_manifest.toml [build].paths")
    runtime_set = set(runtime)
    for item in runtime:
        if item not in name_set or not (root / item).is_file():
            errors.append(f"Runtime file is missing from controlled source: {item}")

    for name in names:
        parent = PurePosixPath(name).parent
        must_package = (
            name in {"LICENSE", "NOTICE.md"}
            or name.startswith(("web/", "nexus_web/"))
            or (name.startswith(("core/", "providers/", "blender_bridge/")) and name.endswith(".py"))
            or (parent == PurePosixPath(".") and name.endswith(".py"))
        )
        if must_package and name not in runtime_set:
            errors.append(f"Runtime manifest omits controlled runtime or legal file: {name}")

    for required in _REQUIRED_FILES:
        if required not in name_set or not (root / required).is_file():
            errors.append(f"Missing required release material: {required}")

    errors.extend(_check_web_vendor_and_licenses(root))
    errors.extend(_check_framework_identity(root, manifest))
    return errors


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate Nexus Tripo Canvas open-source distribution boundaries."
    )
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument(
        "--include-untracked",
        action="store_true",
        help="Include untracked non-ignored files when auditing a local Git working tree.",
    )
    args = parser.parse_args()
    errors = release_errors(args.root.resolve(), include_untracked=args.include_untracked)
    if errors:
        raise SystemExit("\n".join(errors))
    print(
        "Release material checks passed: allowlist boundary, manifest, GPL-3.0-only, "
        "privacy/credential scan, bundled third-party licenses, and embedded Nexus UI Web build identity."
    )


if __name__ == "__main__":
    main()
