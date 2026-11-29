"""add-module.sh and deploy-base.sh find their files in the plugin: python3 tests/test_add_module.py"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1] / "plugins" / "dark-factory" / "scripts"
PLUGIN = HERE.parent


def add(project: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(HERE / "add-module.sh"), *args, "--project", str(project)],
                          capture_output=True, text=True)


class AddModuleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_lists_and_writes_nothing(self):
        proc = add(self.project, "on-call", "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("COPY: scripts/feedback-desk.sh", proc.stdout)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_module_skill_goes_to_agents_skills_behind_the_link(self):
        (self.project / ".agents/skills").mkdir(parents=True)
        (self.project / ".claude").mkdir()
        os.symlink("../.agents/skills", self.project / ".claude/skills")
        proc = add(self.project, "on-call")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((self.project / ".agents/skills/feedback-desk/SKILL.md").is_file())
        self.assertTrue((self.project / ".claude/skills").is_symlink())
        self.assertNotIn("LINK:", proc.stdout)

    def test_module_skill_goes_to_a_v23_skills_directory(self):
        (self.project / ".claude/skills/ship").mkdir(parents=True)
        proc = add(self.project, "monitor")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("v23 layout", proc.stdout)
        self.assertTrue((self.project / ".claude/skills/prod-monitor/SKILL.md").is_file())
        self.assertFalse((self.project / ".agents").exists())

    def test_project_without_skills_gets_agents_skills_and_the_link(self):
        proc = add(self.project, "on-call")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("LINK: .claude/skills -> ../.agents/skills", proc.stdout)
        self.assertEqual(os.readlink(self.project / ".claude/skills"), "../.agents/skills")
        self.assertTrue((self.project / ".claude/skills/feedback-desk/SKILL.md").is_file())

    def test_dry_run_names_the_link_and_makes_none(self):
        proc = add(self.project, "on-call", "--dry-run")
        self.assertIn("LINK: .claude/skills -> ../.agents/skills", proc.stdout)
        self.assertFalse((self.project / ".claude").exists())

    def test_module_without_a_skill_makes_no_link(self):
        proc = add(self.project, "release")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse((self.project / ".claude/skills").exists())

    def test_aliases_copy_the_module_without_its_manifest(self):
        for alias, expected in (("on-call", "scripts/feedback-desk.sh"),
                                ("monitor", "scripts/ops/prod_monitor/prod-monitor.sh"),
                                ("release", "scripts/release.sh")):
            with tempfile.TemporaryDirectory() as d:
                proc = add(Path(d), alias)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertTrue((Path(d) / expected).is_file(), alias)
                self.assertFalse((Path(d) / "MANIFEST.md").exists(), alias)
                self.assertTrue((Path(d) / expected).stat().st_mode & 0o111, alias)

    def test_agent_codex_installs_the_codex_project_layer(self):
        import tomllib
        for alias in ("agent-codex", "codex"):
            with tempfile.TemporaryDirectory() as d:
                proc = add(Path(d), alias)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                hooks = json.loads((Path(d) / ".codex/hooks.json").read_text())["hooks"]
                start = hooks["SessionStart"][0]
                self.assertEqual(start["matcher"], "")  # startup, resume and compact alike
                self.assertIn("scripts/agent/session-start.sh\" codex", start["hooks"][0]["command"])
                conf = tomllib.loads((Path(d) / ".codex/config.toml").read_text())
                self.assertEqual(conf["default_permissions"], "dark-factory")  # the lead only with the coordinator module
                lead = conf["permissions"]["dark-factory-lead"]
                self.assertEqual(lead["extends"], ":read-only")
                self.assertNotIn("write", repr(lead["filesystem"]))
                self.assertEqual(lead["filesystem"][":workspace_roots"]["**/.env*"], "deny")
                profile = conf["permissions"]["dark-factory"]
                self.assertEqual(profile["extends"], ":workspace")
                roots = profile["filesystem"][":workspace_roots"]
                self.assertEqual(roots["**/.env*"], "deny")
                # an unattended run commits; the git hooks and config stay out of its reach (pilot 2026-11-14)
                self.assertEqual((roots[".git"], roots[".git/hooks"], roots[".git/config"]), ("write", "read", "read"))
                self.assertIn("glob_scan_max_depth", profile["filesystem"])  # Linux expands `**` itself
                for secret in ("~/.ssh", "~/.codex/auth.json", "~/.claude/.credentials.json"):
                    self.assertEqual(profile["filesystem"][secret], "deny", secret)
                    self.assertEqual(lead["filesystem"][secret], "deny", secret)
                self.assertIs(conf["plugins"]["dark-factory@dark-factory"]["enabled"], True)
                rules = (Path(d) / ".codex/rules/dark-factory.rules").read_text()
                self.assertEqual(rules.count('decision = "forbidden"'), rules.count("prefix_rule("))
                for form in ('"--force"', '"--no-verify"', '"core.hooksPath"', '["gh", "pr", "merge"]'):
                    self.assertIn(form, rules)
                self.assertFalse((Path(d) / "MANIFEST.md").exists())

    def test_release_installs_the_workflow_and_the_tests(self):
        add(self.project, "release")
        self.assertTrue((self.project / ".github/workflows/release.yml").is_file())
        self.assertTrue((self.project / "app/tests/integration/test_release_script.py").is_file())

    def test_factory_skeleton_goes_into_an_empty_repository(self):
        proc = add(self.project, "factory")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for rel in ("registry.md", "machines/README.md", "notes/README.md", ".claude/settings.json"):
            self.assertTrue((self.project / rel).is_file(), rel)
        self.assertFalse((self.project / "MANIFEST.md").exists())
        settings = json.loads((self.project / ".claude/settings.json").read_text())
        self.assertIs(settings["enabledPlugins"]["dark-factory@dark-factory"], True)
        self.assertRegex(settings["extraKnownMarketplaces"]["dark-factory"]["source"]["ref"], r"^v\d+$")
        self.assertEqual(add(self.project, "factory").returncode, 0)
        self.assertIn("SKIP (exists): registry.md", add(self.project, "factory").stdout)

    def test_server_settings_go_to_the_main_checkout_from_a_worktree(self):
        main, wt = self.project / "main", self.project / "main/.claude/worktrees/dev"
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t"}
        subprocess.run(["git", "init", "-q", str(main)], check=True)
        subprocess.run(["git", "-C", str(main), "commit", "-q", "--allow-empty", "-m", "one"], check=True, env=env)
        subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(wt)], check=True)
        proc = add(wt, "feature-pipeline")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((main / ".claude/factory/feature-pipeline.json").is_file())
        self.assertFalse((wt / ".claude/factory").exists())
        self.assertIn(f"Server files (.claude/factory/): {main}", proc.stdout)

    def test_coordinator_puts_its_switch_into_the_main_checkout(self):
        main, wt = self.project / "main", self.project / "main/.claude/worktrees/dev"
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t"}
        subprocess.run(["git", "init", "-q", str(main)], check=True)
        subprocess.run(["git", "-C", str(main), "commit", "-q", "--allow-empty", "-m", "one"], check=True, env=env)
        subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(wt)], check=True)
        proc = add(wt, "coordinator")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((main / ".claude/factory/coordinator.env").is_file())
        self.assertFalse((wt / ".claude/factory").exists())
        self.assertFalse((main / "MANIFEST.md").exists())
        self.assertIn("SKIP (exists)", add(wt, "coordinator").stdout)  # a second run keeps the file

    def test_coordinator_dry_run_writes_nothing(self):
        proc = add(self.project, "coordinator", "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("coordinator.env", proc.stdout)
        self.assertFalse((self.project / ".claude").exists())

    def codex_default(self) -> str:
        lines = (self.project / ".codex/config.toml").read_text().splitlines()
        return next(line for line in lines if line.startswith("default_permissions"))

    def test_with_agent_codex_the_coordinator_makes_the_codex_session_read_only(self):
        self.assertEqual(add(self.project, "agent-codex").returncode, 0)
        self.assertEqual(self.codex_default(), 'default_permissions = "dark-factory"')
        dry = add(self.project, "coordinator", "--dry-run")
        self.assertIn('SET: .codex/config.toml default_permissions = "dark-factory-lead"', dry.stdout)
        self.assertEqual(self.codex_default(), 'default_permissions = "dark-factory"')
        proc = add(self.project, "coordinator")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.codex_default(), 'default_permissions = "dark-factory-lead"')
        self.assertIn("[permissions.dark-factory]", (self.project / ".codex/config.toml").read_text())  # the writer stays
        self.assertFalse((self.project / ".codex/config.toml.bak").exists())
        self.assertIn("already starts in dark-factory-lead", add(self.project, "coordinator").stdout)

    def test_agent_codex_added_after_the_coordinator_starts_read_only(self):
        self.assertEqual(add(self.project, "coordinator").returncode, 0)
        self.assertEqual(add(self.project, "agent-codex").returncode, 0)
        self.assertEqual(self.codex_default(), 'default_permissions = "dark-factory-lead"')

    def test_without_the_coordinator_agent_codex_keeps_the_writer(self):
        proc = add(self.project, "agent-codex")
        self.assertNotIn("dark-factory-lead\" (the read-only lead)", proc.stdout)
        self.assertEqual(self.codex_default(), 'default_permissions = "dark-factory"')

    def test_an_old_codex_config_without_the_lead_profile_is_left_alone_and_named(self):
        (self.project / ".codex").mkdir()
        old = 'default_permissions = "dark-factory"\n\n[permissions.dark-factory]\nextends = ":workspace"\n'
        (self.project / ".codex/config.toml").write_text(old)
        proc = add(self.project, "coordinator")
        self.assertIn("has no [permissions.dark-factory-lead] profile", proc.stdout)
        self.assertEqual((self.project / ".codex/config.toml").read_text(), old)  # a read-only default without it fails

    def test_project_without_a_value_is_refused(self):
        for args in (["release", "--project"], ["release", "--project", ""]):
            proc = subprocess.run(["bash", str(HERE / "add-module.sh"), *args], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("✗ --project needs a directory", proc.stderr)

    def test_no_module_prints_a_usage_line(self):
        proc = subprocess.run(["bash", str(HERE / "add-module.sh")], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("Usage: add-module.sh", proc.stderr)
        self.assertNotRegex(proc.stderr, r"line \d+")

    def test_never_overwrites(self):
        (self.project / "scripts").mkdir()
        (self.project / "scripts/feedback-desk.sh").write_text("mine\n")
        proc = add(self.project, "feedback-desk")
        self.assertIn("SKIP (exists): scripts/feedback-desk.sh", proc.stdout)
        self.assertEqual((self.project / "scripts/feedback-desk.sh").read_text(), "mine\n")

    def test_every_module_has_a_directory_and_a_setup_section(self):
        for module in ("feedback-desk", "prod-monitor", "release-tag", "observability", "code-audit", "feature-pipeline", "factory",
                       "agent-codex"):
            manifest = (PLUGIN / "templates" / module / "MANIFEST.md").read_text()
            self.assertIn("## Setup by /dark-factory:add", manifest, module)
        proc = add(self.project, "no-such-module")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(add(self.project, "base").returncode, 2)


class FindsFilesInThePluginTest(unittest.TestCase):
    """From a project directory with no checkout of the repository anywhere near, both scripts resolve the plugin."""

    def test_deploy_base_dry_run_uses_the_plugin_templates(self):
        with tempfile.TemporaryDirectory() as d:
            proc = subprocess.run(["bash", str(HERE / "deploy-base.sh"), str(Path(d) / "app"), "--dry-run"],
                                  capture_output=True, text=True, cwd=d)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("COPY: AGENTS.md", proc.stdout)
            self.assertIn("COPY: .claude/skills", proc.stdout)
            self.assertIn("Template: dark-factory plugin templates/base @", proc.stdout)

    def deploy(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(HERE / "deploy-base.sh"), *args], capture_output=True, text=True)

    def test_option_without_its_value_is_a_usage_error(self):
        for opt in ("--fence-level", "--fail-closed"):
            with tempfile.TemporaryDirectory() as d:
                proc = self.deploy(str(Path(d) / "app"), opt)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertIn(opt, proc.stdout + proc.stderr)
                self.assertIn("Usage", proc.stdout + proc.stderr)

    def test_an_existing_settings_file_names_the_fence_blocks_it_lacks(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".claude").mkdir()
            (Path(d) / ".claude/settings.json").write_text('{"permissions": {"allow": ["Bash(ls:*)"]}}\n')
            proc = self.deploy(d)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            for missing in ("sandbox", "permissions.deny", "permissions.ask", "SessionStart"):
                self.assertIn(missing, proc.stdout)
            self.assertIn("add/base.md", proc.stdout)

    def test_only_the_scripts_this_run_copied_become_executable(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "scripts").mkdir()
            (Path(d) / "scripts/notes.txt").write_text("mine\n")
            self.assertEqual(self.deploy(d).returncode, 0)
            self.assertFalse(os.access(Path(d) / "scripts/notes.txt", os.X_OK))
            self.assertTrue(os.access(Path(d) / "scripts/merge-feature.sh", os.X_OK))
            self.assertTrue(os.access(Path(d) / ".githooks/pre-push", os.X_OK))

    def test_harness_diff_reads_the_canon_from_the_plugin_directory(self):
        with tempfile.TemporaryDirectory() as d:
            project = Path(d) / "app"
            subprocess.run(["bash", str(HERE / "deploy-base.sh"), str(project)], check=True, capture_output=True)
            self.assertRegex((project / ".harness/base-sha").read_text().strip(), r"^(v\d+|[0-9a-f]{40})$")
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            proc = subprocess.run(["bash", str(project / "scripts/harness-diff.sh"), str(PLUGIN)],
                                  capture_output=True, text=True, cwd=project)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("identical", proc.stdout)
            self.assertNotIn("missing", proc.stdout)

    def test_copier_answers_carry_the_same_ref_and_no_template_file_is_copied(self):
        with tempfile.TemporaryDirectory() as d:
            project = Path(d) / "app"
            subprocess.run(["bash", str(HERE / "deploy-base.sh"), str(project)], check=True, capture_output=True)
            ref = (project / ".harness/base-sha").read_text().strip()
            answers = (project / ".copier-answers.yml").read_text()
            self.assertIn(f"_commit: {ref}\n", answers)
            self.assertIn("_src_path: gh:ruslantrachuk/dark-factory\n", answers)
            self.assertEqual(list(project.rglob("*.jinja")), [])


if __name__ == "__main__":
    unittest.main()
