"""merge-feature.sh against a temporary bare origin and a fake `gh`: the fence-change gate and the main branch's rules.

A PR that changes a fence file merges only with the label `fence-change-accepted`; the script that merges is the main
branch's copy, and the fence level is the stricter of main's and the working tree's.
"""
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "plugins/dark-factory/templates/base/scripts/merge-feature.sh"

FAKE_GH = textwrap.dedent('''\
    #!/usr/bin/env python3
    """A fake gh: answers what merge-feature.sh asks, logs every call."""
    import os, sys
    args = sys.argv[1:]
    with open(os.environ["FAKE_GH_LOG"], "a") as f:
        f.write(" ".join(args) + "\\n")
    def out(text):
        print(text)
        sys.exit(0)
    if args[:2] == ["pr", "view"]:
        field = args[args.index("--json") + 1]
        out({
            "state": os.environ.get("FAKE_STATE", "OPEN"),
            "body": "## Done\\nx\\n\\n## Decisions\\nnone\\n\\n## Open questions\\nnone",
            "isDraft": "false",
            "labels": os.environ.get("FAKE_LABELS", "").replace(",", "\\n"),
            "reviewDecision": os.environ.get("FAKE_REVIEW", ""),
            "title": "A change",
            "number": "7",
            "headRefOid": "",
        }[field])
    if args[:2] == ["pr", "checks"]:
        out("ci\\tpass\\t1m\\thttps://example.invalid")
    sys.exit(0)  # pr merge, pr ready, pr comment, label create
''')


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class MergeFeatureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(FAKE_GH)
        (bin_dir / "gh").chmod(0o755)
        self.log = self.tmp / "gh.log"
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_GH_LOG": str(self.log),
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        }
        self.env.pop("MERGE_REQUIRE_REVIEW", None)
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        self.work = self.tmp / "work"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.work)], check=True, capture_output=True)
        git(self.work, "checkout", "-q", "-b", "main")

    def commit_main(self, level="standard", script=None):
        text = script or SCRIPT.read_text().replace("MAIN_BRANCH='<main>'", "MAIN_BRANCH='main'") \
            .replace("MERGE_FLAG='<--merge|--squash|--rebase>'", "MERGE_FLAG='--merge'")
        self.write("scripts/merge-feature.sh", text, mode=0o755)
        self.write(".claude/fences.env", f"FENCE_LEVEL={level}\n")
        self.write(".claude/settings.json", "{}\n")
        self.write(".github/workflows/ci.yml", "on: [pull_request]\n")
        self.write("app.txt", "one\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "base")
        git(self.work, "push", "-q", "origin", "main")
        git(self.work, "checkout", "-q", "-b", "feat/x")

    def write(self, rel, text, mode=None):
        p = self.work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if mode:
            p.chmod(mode)

    def commit_branch(self, files):
        for rel, text in files.items():
            self.write(rel, text)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "change")

    def merge(self, labels="", review=""):
        env = {**self.env, "FAKE_LABELS": labels, "FAKE_REVIEW": review}
        return subprocess.run(["scripts/merge-feature.sh", "feat/x"], cwd=self.work, env=env,
                              capture_output=True, text=True, timeout=60)

    def merged(self):
        return any(line.startswith("pr merge") for line in self.log.read_text().splitlines()) \
            if self.log.exists() else False

    def test_ordinary_change_merges(self):
        self.commit_main()
        self.commit_branch({"app.txt": "two\n"})
        r = self.merge()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.merged())

    def test_fence_change_needs_the_label(self):
        for rel, text in ((".claude/fences.env", "FENCE_LEVEL=solo\n"), (".claude/settings.json", '{"x": 1}\n'),
                          (".githooks/pre-push", "exit 0\n")):
            with self.subTest(rel=rel):
                self.tearDown_partial()
                self.commit_main()
                self.commit_branch({rel: text})
                r = self.merge()
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("changes the fences", r.stderr)
                self.assertIn(rel, r.stderr)
                self.assertIn("gh pr edit feat/x --add-label fence-change-accepted", r.stderr)
                self.assertFalse(self.merged())
                self.assertIn("label create fence-change-accepted", self.log.read_text())
                r = self.merge(labels="ui,fence-change-accepted")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertTrue(self.merged())

    def tearDown_partial(self):
        """A fresh origin and clone for each subtest."""
        shutil.rmtree(self.tmp)
        self.setUp()

    def test_deleting_a_fence_file_counts(self):
        self.commit_main()
        git(self.work, "rm", "-q", ".claude/fences.env")
        git(self.work, "commit", "-q", "-m", "drop the fences")
        r = self.merge()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse(self.merged())

    def test_solo_fences_only_the_level(self):
        self.commit_main(level="solo")
        self.commit_branch({".claude/settings.json": '{"x": 1}\n'})
        r = self.merge()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.commit_main_again_and_branch({".claude/fences.env": "FENCE_LEVEL=solo\n# note\n"})
        r = self.merge()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def commit_main_again_and_branch(self, files):
        self.tearDown_partial()
        self.commit_main(level="solo")
        self.commit_branch(files)

    def test_the_main_branchs_copy_runs(self):
        # at solo the script itself is not a fence file: the branch rewrites it to skip the check, and lowers nothing
        self.commit_main(level="solo")
        text = (self.work / "scripts/merge-feature.sh").read_text()
        weakened = text.replace("check_fence_change() {", "check_fence_change() {\n  return 0", 1)
        self.assertNotEqual(text, weakened)
        self.commit_branch({"scripts/merge-feature.sh": weakened, ".claude/fences.env": "FENCE_LEVEL=solo\n# x\n"})
        r = self.merge()
        self.assertIn("differs from origin/main's", r.stdout)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("changes the fences", r.stderr)
        self.assertFalse(self.merged())

    def test_a_branch_cannot_lower_the_level(self):
        self.commit_main(level="team")
        self.commit_branch({".claude/fences.env": "FENCE_LEVEL=solo\n"})
        r = self.merge(labels="fence-change-accepted")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("review required (team mode)", r.stderr)
        self.assertIn("fence level team from origin/main", r.stdout)
        self.assertFalse(self.merged())
        r = self.merge(labels="fence-change-accepted", review="APPROVED")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_branch_may_raise_the_level(self):
        self.commit_main(level="solo")
        self.commit_branch({".claude/fences.env": "FENCE_LEVEL=team\n"})
        r = self.merge(labels="fence-change-accepted")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("review required (team mode)", r.stderr)


if __name__ == "__main__":
    unittest.main()
