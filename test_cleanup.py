from pathlib import Path
import os
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import agent_cleanup as tool


class AuditTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(HOME=temp.name, GIT_CONFIG_NOSYSTEM="1")
        context = patch.dict(os.environ, env, clear=True)
        context.start()
        self.addCleanup(context.stop)
        self.main = self.root / "repository"
        self.main.mkdir()
        self.tree = self.root / "feature"
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        (self.main / ".gitignore").write_text("node_modules/\n.env\n")
        (self.main / "demo").write_text("first")
        self.git("add", ".")
        self.git("commit", "-qm", "Initial")
        self.git("worktree", "add", "-qb", "topic", str(self.tree))

    def git(self, *args, linked=False):
        subprocess.run(["git", *args], cwd=self.tree if linked else self.main, check=True)

    def report(self, path=None, advance=10):
        return {r["item"]: r for r in tool.audit(path or self.tree, 7, "main",
                                                 time.time() + advance * tool.DAY)}

    def test_merged_and_main(self):
        self.assertEqual(self.report()["worktree"]["decision"], "review")
        self.assertEqual(self.report(self.main)["worktree"]["decision"], "hold")
        self.assertEqual(self.report(advance=0)["worktree"]["reason"], "recent activity")

    def test_locked(self):
        self.git("worktree", "lock", str(self.tree))
        self.assertIn("locked", self.report()["worktree"]["reason"])

    def test_unmerged(self):
        self.git("commit", "--allow-empty", "-qm", "New work", linked=True)
        self.assertIn("not merged", self.report()["worktree"]["reason"])

    def test_hidden(self):
        self.git("update-index", "--assume-unchanged", "demo", linked=True)
        self.assertIn("hidden", self.report()["worktree"]["reason"])

    def test_reflog(self):
        self.git("commit", "--allow-empty", "-qm", "Detached work", linked=True)
        self.git("reset", "--soft", "HEAD^", linked=True)
        self.assertIn("history", self.report()["worktree"]["reason"])

    def test_outputs(self):
        folder = self.tree / "node_modules"
        folder.mkdir()
        (folder / "sample").write_bytes(b"abc")
        rows = self.report()
        self.assertEqual(rows["node_modules"]["bytes"], 3)
        self.assertEqual(rows["node_modules"]["decision"], "review")
        self.assertEqual(rows["worktree"]["decision"], "hold")
        (folder / ".keep").touch()
        self.assertEqual(self.report()["node_modules"]["decision"], "hold")
        self.assertEqual((folder / "sample").read_bytes(), b"abc")

    def test_changed_file(self):
        (self.tree / "demo").write_text("new contents")
        self.assertIn("local edits", self.report()["worktree"]["reason"])

    def test_local_data(self):
        (self.tree / ".env").touch()
        self.assertIn("ignored", self.report()["worktree"]["reason"])

    def test_symlink(self):
        (self.tree / "node_modules").symlink_to(self.main, target_is_directory=True)
        self.assertEqual(self.report()["node_modules"]["decision"], "hold")

    def test_tracked_output(self):
        (self.tree / "target").mkdir()
        (self.tree / "target" / "demo").write_text("tracked")
        self.git("add", "target", linked=True)
        self.assertEqual(self.report()["target"]["reason"], "tracked content")


if __name__ == "__main__":
    unittest.main()
