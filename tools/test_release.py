# SPDX-FileCopyrightText: 2026 ACGGIT
# SPDX-FileCopyrightText: 2026 sunkanwei
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for the Nexus Tripo Canvas open-source release gate and source export."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_release import controlled_files, file_errors, private_path
from prepare_source import prepare


class DistributionBoundaryTests(unittest.TestCase):
    def test_private_paths_are_rejected_and_public_paths_allowed(self) -> None:
        blocked = [
            "notes.md",
            "scratch_plan.md",
            "private_dir/report.json",
            ".env",
            ".env.production",
            ".DS_Store",
            ".ruff_cache/cache",
            ".pytest_cache/README.md",
            "frontend/node_modules/react/index.js",
            "canvas_data/canvas.sqlite3",
            "folder/private.pem",
            "dist/nexus_tripo_canvas-0.1.0.zip",
            "../outside.py",
            "subdir\\windows_sep.py",
        ]
        for name in blocked:
            with self.subTest(blocked=name):
                self.assertTrue(private_path(name))

        allowed = [
            ".gitattributes",
            ".gitignore",
            ".github/workflows/check.yml",
            "__init__.py",
            "README.md",
            "NOTICE.md",
            "CONTRIBUTING.md",
            "SECURITY.md",
            "blender_manifest.toml",
            "docs/English.md",
            "docs/开发.md",
            "core/runner.py",
            "providers/openapi_v3.py",
            "blender_bridge/runtime_host.py",
            "frontend/src/App.tsx",
            "web/THIRD_PARTY_LICENSES.txt",
            "nexus_web/cef/secret_keys.py",
            "tools/check_release.py",
            "tests/test_runner.py",
        ]
        for name in allowed:
            with self.subTest(allowed=name):
                self.assertFalse(private_path(name))

    def test_symlinks_and_escaping_targets_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "real.py").write_text("value = 1\n", encoding="utf-8")
            try:
                (root / "link.py").symlink_to(root / "real.py")
            except OSError as exc:
                self.skipTest(f"symlink creation unavailable: {exc}")
            self.assertEqual(file_errors(root, ["real.py"]), [])
            self.assertTrue(file_errors(root, ["link.py"]))

    def test_secret_patterns_are_blocked_without_echoing_secret(self) -> None:
        samples = [
            "gh" + "p_" + "a" * 36,
            "tsk" + "_" + "x" * 28,
            "LT" + "AI" + "5tAbCdEfGh123456",
            "-----" + "BEGIN RSA PRIVATE KEY-----\nbody\n",
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs").mkdir()
            for idx, value in enumerate(samples):
                filename = f"docs/leak_{idx}.txt"
                (root / filename).write_text(value, encoding="utf-8")
                errors = file_errors(root, [filename])
                with self.subTest(sample=idx):
                    self.assertTrue(errors)
                    self.assertNotIn(value.strip(), "\n".join(errors))

    def test_personal_user_paths_are_rejected(self) -> None:
        samples = [
            "/Us" + "ers/alice/project",
            "/ho" + "me/alice/project",
            "C:\\Us" + "ers\\alice\\project",
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs").mkdir()
            for idx, value in enumerate(samples):
                filename = f"docs/path_{idx}.md"
                (root / filename).write_text(value + "\n", encoding="utf-8")
                with self.subTest(sample=idx):
                    self.assertTrue(file_errors(root, [filename]))

    @unittest.skipIf(os.name == "nt", "POSIX mode bits check")
    def test_restrictive_permissions_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app.py"
            target.write_text("x = 1\n", encoding="utf-8")
            target.chmod(0o600)
            errors = file_errors(root, ["app.py"])
            self.assertTrue(any("world-readable" in e for e in errors))
            target.chmod(0o644)
            self.assertEqual(file_errors(root, ["app.py"]), [])

    def test_controlled_files_skips_caches_in_non_git_copy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "app.py").write_text("x = 1\n", encoding="utf-8")
            cache = root / "tools" / "__pycache__"
            cache.mkdir(parents=True)
            (cache / "check_release.cpython-311.pyc").write_bytes(b"\0pyc")
            nm = root / "frontend" / "node_modules" / "pkg"
            nm.mkdir(parents=True)
            (nm / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
            self.assertEqual(controlled_files(root), ["app.py"])

    def test_prepare_and_sync_prune_deleted_files_and_preserve_git(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "src"
            dst = base / "pub"
            src.mkdir()
            (src / "app.py").write_text("x = 1\n", encoding="utf-8")
            (src / "docs").mkdir()
            (src / "docs" / "keep.md").write_text("hello\n", encoding="utf-8")

            with patch("prepare_source.release_errors", return_value=[]):
                prepare(src, dst, sync=False)
                self.assertTrue((dst / "app.py").is_file())
                self.assertTrue((dst / "docs" / "keep.md").is_file())

                # Simulate an existing public git checkout with a stale file and conflicting dir/symlink
                (dst / ".git").mkdir()
                (dst / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
                (dst / "docs" / "stale.md").write_text("old\n", encoding="utf-8")
                (dst / "app.py").unlink()
                (dst / "app.py").mkdir()
                (dst / "app.py" / "nested.txt").write_text("conflict\n", encoding="utf-8")

                prepare(src, dst, sync=True)
                self.assertTrue((dst / ".git" / "HEAD").is_file())
                self.assertFalse((dst / "docs" / "stale.md").exists())
                self.assertTrue((dst / "docs" / "keep.md").is_file())
                self.assertTrue((dst / "app.py").is_file())

                with self.assertRaises(ValueError):
                    prepare(src, src, sync=True)
                with self.assertRaises(ValueError):
                    prepare(src, src / "inside", sync=False)
                with self.assertRaises(ValueError):
                    prepare(src, base, sync=True)


if __name__ == "__main__":
    unittest.main()
