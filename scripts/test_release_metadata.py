#!/usr/bin/env python3

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import prepare_release_metadata
import validate_release_metadata as metadata


ROOT = Path(__file__).resolve().parent.parent


class ReleaseWorkflowTests(unittest.TestCase):
    def test_interrupted_drafts_resume_and_unsafe_release_state_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory(prefix="originhdrfix-release-api-") as directory:
            root = Path(directory)
            (root / "notes.md").write_text("## What's Changed in 2.0.0\n\n* Fix HDR support.\n", encoding="utf-8")
            (root / "package.zip").write_bytes(b"module package bytes")
            completed = subprocess.run(
                ["node", str(ROOT / "scripts/test_release.js"), directory],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

class ReleaseMetadataTests(unittest.TestCase):
    def test_version_bump_needs_no_prepared_changelog_or_update_json(self) -> None:
        with tempfile.TemporaryDirectory(prefix="originhdrfix-release-") as directory:
            root = Path(directory)
            (root / "module").mkdir()
            (root / "update").mkdir()
            module = (ROOT / "module/module.prop").read_text(encoding="utf-8")
            values = metadata.read_module_prop()
            module = module.replace(f"version={values['version']}\n", "version=v2.0.0\n")
            module = module.replace(f"versionCode={values['versionCode']}\n", "versionCode=20\n")
            (root / "module/module.prop").write_text(module, encoding="utf-8")
            history = "## What's Changed in 1.0.0\n\n* Existing release history.\n"
            (root / "update/CHANGELOG.md").write_text("# Changelog\n\n" + history, encoding="utf-8")
            notes = (
                "## What's Changed in 2.0.0\n\n### Features\n\n"
                "* New HDR support in [#12](https://github.com/example/repo/pull/12)\n"
                "* Support @mentions in app names.\n"
            )
            notes_path = root / "notes.md"
            notes_path.write_text(notes, encoding="utf-8")

            with patch.object(metadata, "ROOT", root), contextlib.redirect_stdout(io.StringIO()):
                with patch.object(sys, "argv", ["validate", "--tag", "v2.0.0"]):
                    metadata.main()
                prepare_release_metadata.prepare_release(notes_path, 42)
                with patch.object(sys, "argv", [
                    "validate", "--tag", "v2.0.0", "--check-release", "--version-code", "42",
                ]):
                    metadata.main()

            changelog = (root / "update/CHANGELOG.md").read_text(encoding="utf-8")
            self.assertEqual(changelog, f"# Changelog\n\n{notes}\n{history}")
            self.assertEqual(notes_path.read_text(encoding="utf-8"), notes)
            update = json.loads((root / "update/update.json").read_text(encoding="utf-8"))
            self.assertEqual(update["version"], "v2.0.0")
            self.assertEqual(update["versionCode"], 42)
            self.assertTrue(update["zipUrl"].endswith("/v2.0.0/OriginHDRFix-v2.0.0-42.zip"))
            self.assertEqual((root / "module/module.prop").read_text(encoding="utf-8"), module)

            # A second release must retain both earlier entries without regenerating them.
            module = module.replace("version=v2.0.0\n", "version=v2.0.1\n")
            (root / "module/module.prop").write_text(module, encoding="utf-8")
            next_notes = "## What's Changed in 2.0.1\n\n* Fix HDR support.\n"
            notes_path.write_text(next_notes, encoding="utf-8")
            with patch.object(metadata, "ROOT", root):
                prepare_release_metadata.prepare_release(notes_path, 43)
            self.assertEqual(
                (root / "update/CHANGELOG.md").read_text(encoding="utf-8"),
                "# Changelog\n\n" + next_notes + "\n" + changelog.removeprefix("# Changelog\n\n"),
            )

    def test_release_validation_rejects_stale_version_code_in_metadata_or_asset_name(self) -> None:
        with tempfile.TemporaryDirectory(prefix="originhdrfix-release-") as directory:
            root = Path(directory)
            (root / "module").mkdir()
            (root / "update").mkdir()
            module = (ROOT / "module/module.prop").read_text(encoding="utf-8")
            (root / "module/module.prop").write_text(module, encoding="utf-8")
            version = metadata.read_module_prop()["version"]
            (root / "update/CHANGELOG.md").write_text("# Changelog\n\n", encoding="utf-8")
            notes_path = root / "notes.md"
            notes_path.write_text(
                f"## What's Changed in {version.removeprefix('v')}\n\n* Fix HDR support.\n",
                encoding="utf-8",
            )
            with patch.object(metadata, "ROOT", root):
                prepare_release_metadata.prepare_release(notes_path, 42)
                update = json.loads((root / "update/update.json").read_text(encoding="utf-8"))
                for field, stale_value, expected_error in (
                    ("versionCode", 20, "versionCode does not match --version-code"),
                    ("zipUrl", update["zipUrl"].replace("-42.zip", "-20.zip"), "zipUrl must reference"),
                ):
                    with self.subTest(field=field):
                        (root / "update/update.json").write_text(
                            json.dumps(update | {field: stale_value}), encoding="utf-8"
                        )
                        errors = io.StringIO()
                        with patch.object(sys, "argv", [
                            "validate", "--check-release", "--version-code", "42",
                        ]), contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as result:
                            metadata.main()
                        self.assertEqual(result.exception.code, 1)
                        self.assertIn(expected_error, errors.getvalue())

    def test_release_validation_requires_a_positive_version_code(self) -> None:
        for arguments in ([], ["--version-code", "0"], ["--version-code", "-1"]):
            with self.subTest(arguments=arguments):
                with patch.object(sys, "argv", [
                    "validate", "--check-release", *arguments,
                ]), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                    metadata.main()
                self.assertEqual(result.exception.code, 2)

    def test_source_validation_rejects_tag_mismatch(self) -> None:
        with patch.object(sys, "argv", ["validate", "--tag", "v999.0.0"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                metadata.main()
            self.assertEqual(result.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
