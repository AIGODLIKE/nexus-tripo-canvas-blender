# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Export or cleanly sync a history-free, audited public source copy without private files."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

from check_release import ROOT, controlled_files, release_errors


def _copy_with_normalized_mode(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)
    shutil.copyfile(src, dst)
    if os.name != "nt":
        mode = 0o755 if dst.suffix.lower() == ".dylib" else 0o644
        dst.chmod(mode)


def _normalize_dir_modes(root: Path) -> None:
    if os.name == "nt":
        return
    for path in root.rglob("*"):
        if ".git" in path.relative_to(root).parts:
            continue
        if path.is_dir():
            path.chmod(0o755)


def prepare(
    root: Path,
    destination: Path,
    *,
    sync: bool = False,
    include_untracked: bool = False,
) -> None:
    root, destination = root.resolve(), destination.absolute()
    dest_resolved = destination.resolve()
    if (
        destination == root
        or dest_resolved == root
        or root in destination.parents
        or root in dest_resolved.parents
        or destination in root.parents
        or dest_resolved in root.parents
    ):
        raise ValueError("Source destination must be outside the source repository")

    names = controlled_files(root, include_untracked=include_untracked)
    errors = release_errors(root, names)
    if errors:
        raise ValueError("\n".join(errors))

    if not sync:
        if destination.exists() or destination.is_symlink():
            raise ValueError("Source destination must not already exist (use --sync to update an existing copy)")
        destination.mkdir(parents=True)
        try:
            for name in names:
                _copy_with_normalized_mode(root / name, destination / name)
            _normalize_dir_modes(destination)
            errors = release_errors(destination, names)
            if errors:
                raise ValueError("\n".join(errors))
        except BaseException:
            shutil.rmtree(destination)
            raise
        return

    if not destination.is_dir() or destination.is_symlink():
        raise ValueError("Sync destination must already exist as a regular directory")

    target_set = set(names)
    for existing in sorted(destination.rglob("*"), reverse=True):
        rel = existing.relative_to(destination)
        if rel.parts[0] == ".git":
            continue
        rel_posix = rel.as_posix()
        if existing.is_file() or existing.is_symlink():
            if rel_posix not in target_set:
                existing.unlink()
        elif existing.is_dir():
            try:
                existing.rmdir()
            except OSError:
                pass

    for name in names:
        _copy_with_normalized_mode(root / name, destination / name)
    _normalize_dir_modes(destination)

    errors = release_errors(destination, names)
    if errors:
        raise ValueError("\n".join(errors))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prepare or cleanly sync a history-free local public source copy; never commits or uploads."
    )
    parser.add_argument("destination", type=Path)
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Update an existing public sync directory in place, preserving its .git directory and pruning deleted files.",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Allow exporting from a working tree with uncommitted changes (for local dry-run verification).",
    )
    args = parser.parse_args()
    if not args.allow_dirty and subprocess.check_output(["git", "-C", str(ROOT), "status", "--porcelain"]):
        raise SystemExit("Commit the reviewed source before preparing its public copy")
    prepare(ROOT, args.destination, sync=args.sync, include_untracked=args.allow_dirty)
    action = "Synced" if args.sync else "Prepared"
    print(f"{action} an audited, history-free local public source copy.")


if __name__ == "__main__":
    main()
