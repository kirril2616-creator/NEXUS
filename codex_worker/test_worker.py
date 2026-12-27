import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

from codex_worker.worker import (
    build_request_diff,
    ensure_private_directory,
    write_private_config,
    run_command,
    describe_xingchi_error,
    list_workspace_export_files,
    resolve_export_file,
)



class XingchiDiagnosticTests(unittest.TestCase):
    def test_rate_limit_error_includes_provider_code_and_retry_headers(self):
        details = describe_xingchi_error(
            429,
            {
                "Retry-After": "30",
                "X-Request-ID": "provider-request-123",
                "X-RateLimit-Remaining": "0",
            },
            b'{"error":{"type":"rate_limit_error","code":"rate_limit_exceeded","message":"Slow down"}}',
        )
        self.assertIn("429", details)
        self.assertIn("rate_limit_exceeded", details)
        self.assertIn("provider-request-123", details)
        self.assertIn("retry-after", details)
        self.assertIn("Slow down", details)

    def test_diagnostics_redact_api_and_bearer_secrets(self):
        from unittest.mock import patch
        with patch.multiple(
            "codex_worker.worker",
            XINGCHI_API_KEY="xingchi-secret",
            TOKEN="worker-secret",
            DATABASE_URL="postgres-secret",
        ):
            details = describe_xingchi_error(
                429,
                {},
                b'{"error":{"message":"xingchi-secret Bearer worker-secret postgres-secret"}}',
            )
        self.assertNotIn("xingchi-secret", details)
        self.assertNotIn("worker-secret", details)
        self.assertNotIn("postgres-secret", details)
        self.assertIn("[REDACTED]", details)


class CommandEnvironmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_git_helper_does_not_inherit_worker_secrets(self):
        with tempfile.TemporaryDirectory() as temporary:
            script = (
                "import os; "
                "print('|'.join(key for key in "
                "('XINGCHI_API_KEY', 'NEXUS_CODEX_WORKER_TOKEN', 'DATABASE_URL') "
                "if key in os.environ))"
            )
            previous = {
                "XINGCHI_API_KEY": "test-secret",
                "NEXUS_CODEX_WORKER_TOKEN": "test-token",
                "DATABASE_URL": "postgres://test",
            }
            from unittest.mock import patch
            with patch.dict(os.environ, previous):
                code, output, error = await run_command(
                    [sys.executable, "-c", script], Path(temporary)
                )
            self.assertEqual(code, 0, error)
            self.assertEqual(output.strip(), "")

    async def test_large_command_output_is_not_truncated_by_default_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            code, output, error = await run_command(
                [sys.executable, "-c", "print('x' * 20000)"],
                Path(temporary),
                max_output_chars=25000,
            )
            self.assertEqual(code, 0, error)
            self.assertEqual(len(output.strip()), 20000)


    async def test_git_diff_uses_builtin_diff_without_external_program(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "codex-test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Codex Test"], cwd=root, check=True)
            target = root / "example.txt"
            target.write_text("before\\n", encoding="utf-8")
            subprocess.run(["git", "add", "example.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "test"], cwd=root, check=True)
            target.write_text("after\\n", encoding="utf-8")

            code, output, error = await run_command(
                ["git", "diff", "HEAD", "--"], root, timeout=30
            )

            self.assertEqual(code, 0, error)
            self.assertIn("-before", output)
            self.assertIn("+after", output)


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


class WorkspaceExportTests(unittest.TestCase):
    def test_file_listing_excludes_secrets_and_git_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "index.html").write_text("<h1>Game</h1>", encoding="utf-8")
            (root / ".env").write_text("TOKEN=private", encoding="utf-8")
            (root / ".env.example").write_text("TOKEN=replace-me", encoding="utf-8")
            (root / "credentials.json").write_text("{}", encoding="utf-8")
            (root / ".git").mkdir()
            (root / ".git" / "config").write_text("private", encoding="utf-8")

            files = list_workspace_export_files(root)
            names = {item["path"] for item in files}

            self.assertIn("index.html", names)
            self.assertIn(".env.example", names)
            self.assertNotIn(".env", names)
            self.assertNotIn("credentials.json", names)
            self.assertFalse(any(name.startswith(".git/") for name in names))

    def test_file_resolver_rejects_parent_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            root.mkdir()
            outside = Path(temporary) / "outside.txt"
            outside.write_text("private", encoding="utf-8")

            with self.assertRaises(HTTPException):
                resolve_export_file(root, "../outside.txt")

    def test_file_resolver_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            root.mkdir()
            outside = Path(temporary) / "outside.txt"
            outside.write_text("private", encoding="utf-8")
            (root / "link.txt").symlink_to(outside)

            with self.assertRaises(HTTPException):
                resolve_export_file(root, "link.txt")

    def test_file_resolver_returns_only_regular_workspace_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            expected = root / "index.html"
            expected.write_text("<h1>Game</h1>", encoding="utf-8")

            resolved = resolve_export_file(root, "index.html")

            self.assertEqual(resolved, expected)
            self.assertEqual(resolved.read_text(encoding="utf-8"), "<h1>Game</h1>")


if __name__ == "__main__":
    unittest.main()
