import unittest

from codex_worker.worker import build_request_diff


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
