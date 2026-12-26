import os
import tempfile
import unittest
from pathlib import Path

from codex_worker.worker import (
    build_request_diff,
    ensure_private_directory,
    write_private_config,
)


class WorkspaceDiffTests(unittest.TestCase):
    def test_existing_file_delta_excludes_older_changes(self):
        before = {"web/snake.html": (0o644, b"old saved line\nshared line\n")}
        after = {"web/snake.html": (0o644, b"old saved line\nnew line\n")}
        files, diff, stat = build_request_diff(before, after)

        self.assertEqual(files, ["web/snake.html"])
        self.assertIn("-shared line", diff)
        self.assertIn("+new line", diff)
        self.assertNotIn("-old saved line", diff)
        self.assertIn("1 file changed", stat)
        self.assertIn("1 insertions(+)", stat)
        self.assertIn("1 deletions(-)", stat)

    def test_no_changes_returns_empty_report(self):
        snapshot = {"web/app.js": (0o644, b"unchanged\n")}
        self.assertEqual(build_request_diff(snapshot, snapshot), ([], "", ""))

    def test_added_and_deleted_files_are_reported(self):
        files, diff, stat = build_request_diff(
            {},
            {"new.txt": (0o644, b"new file\n")},
        )
        self.assertEqual(files, ["new.txt"])
        self.assertIn("+new file", diff)
        self.assertIn("1 file changed", stat)

        files, diff, _ = build_request_diff(
            {"old.txt": (0o644, b"old file\n")},
            {},
        )
        self.assertEqual(files, ["old.txt"])
        self.assertIn("-old file", diff)

    def test_binary_file_is_not_decoded_as_text(self):
        files, diff, _ = build_request_diff(
            {"image.bin": (0o644, b"\x00old")},
            {"image.bin": (0o644, b"\x00new")},
        )
        self.assertEqual(files, ["image.bin"])
        self.assertIn("Binary or non-text file changed", diff)


    def test_private_tmp_replaces_symlink_without_touching_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "tenant"
            home.mkdir()
            victim = root / "victim"
            victim.mkdir()
            (home / "tmp").symlink_to(victim, target_is_directory=True)

            private_tmp = ensure_private_directory(home / "tmp", os.getuid(), os.getgid())

            self.assertTrue(private_tmp.is_dir())
            self.assertFalse(private_tmp.is_symlink())
            self.assertTrue(victim.is_dir())

    def test_config_write_replaces_symlink_instead_of_following_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            victim = home / "victim.txt"
            victim.write_text("must stay unchanged", encoding="utf-8")
            config = home / "config.toml"
            config.symlink_to(victim)

            write_private_config(config, "model = \"safe\"\n", os.getuid(), os.getgid())

            self.assertEqual(victim.read_text(encoding="utf-8"), "must stay unchanged")
            self.assertEqual(config.read_text(encoding="utf-8"), "model = \"safe\"\n")
            self.assertFalse(config.is_symlink())

    def test_mode_only_change_is_reported(self):
        files, diff, stat = build_request_diff(
            {"script.sh": (0o644, b"echo ok\n")},
            {"script.sh": (0o755, b"echo ok\n")},
        )
        self.assertEqual(files, ["script.sh"])
        self.assertIn("File mode changed", diff)
        self.assertIn("1 file changed", stat)


if __name__ == "__main__":
    unittest.main()
