"""The pre-push test gate: patterns that match no tracked file are a gate that never fires — it says so."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

HOOK = Path(__file__).resolve().parents[3] / ".githooks" / "pre-push"


def _git(cwd: Path, *args: str, **env_extra: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    env.update(env_extra)
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True)


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    (work / ".githooks").mkdir()
    shutil.copy(HOOK, work / ".githooks" / "pre-push")
    _git(work, "config", "core.hooksPath", ".githooks")
    _git(work, "remote", "add", "origin", str(origin))
    for name, text in files.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(text)
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "init")
    return work


def test_patterns_matching_no_file_are_said_out_loud(tmp_path: Path) -> None:
    work = _repo(tmp_path, {"src/index.ts": "export {}\n", "package.json": "{}\n"})

    result = _git(work, "push", "-q", "origin", "main")

    assert "CODE_PATTERNS match no tracked file" in result.stderr


def test_patterns_matching_the_layout_stay_quiet(tmp_path: Path) -> None:
    work = _repo(tmp_path, {"app/src/x.txt": "x\n", "README.md": "r\n"})
    _git(work, "push", "-q", "--no-verify", "origin", "main")  # the code itself is not under test here
    (work / "README.md").write_text("r2\n")
    _git(work, "commit", "-qam", "docs")

    result = _git(work, "push", "-q", "origin", "main")

    assert "match no tracked file" not in result.stderr


def test_pytest_runs_without_proxy_env(tmp_path: Path) -> None:
    work = _repo(tmp_path, {"app/src/x.py": "x = 1\n", "app/frontend/app.js": "export {}\n"})
    hook = work / ".githooks" / "pre-push"
    hook.write_text(hook.read_text().replace("E2E_GATE=0", "E2E_GATE=1"))
    _git(work, "commit", "-qam", "enable e2e gate")
    _git(work, "push", "-q", "--no-verify", "origin", "main")

    log = tmp_path / "pytest-calls"
    fake_py = work / "app" / ".venv" / "bin" / "python"
    fake_py.parent.mkdir(parents=True)
    fake_py.write_text(
        f"""#!/usr/bin/env bash
if [ "${{1:-}}" = "-c" ]; then exit 0; fi
if [ "${{1:-}}" = "-m" ] && [ "${{2:-}}" = "pytest" ]; then
  echo "$*" >> "{log}"
  for var in ALL_PROXY all_proxy HTTP_PROXY http_proxy HTTPS_PROXY https_proxy; do
    if [ -n "${{!var+x}}" ]; then
      echo "proxy var still set: $var" >&2
      exit 1
    fi
  done
  exit 0
fi
exit 1
"""
    )
    fake_py.chmod(0o755)

    (work / "app" / "src" / "x.py").write_text("x = 2\n")
    (work / "app" / "frontend" / "app.js").write_text("export const x = 2\n")
    _git(work, "commit", "-qam", "touch code and frontend")

    _git(
        work,
        "push",
        "-q",
        "origin",
        "main",
        ALL_PROXY="socks5h://127.0.0.1:1080",
        all_proxy="socks5h://127.0.0.1:1080",
        HTTP_PROXY="http://127.0.0.1:8080",
        http_proxy="http://127.0.0.1:8080",
        HTTPS_PROXY="http://127.0.0.1:8080",
        https_proxy="http://127.0.0.1:8080",
    )

    calls = log.read_text().splitlines()
    assert any("tests/" in line and "not e2e" in line for line in calls), calls
    assert any("tests/e2e" in line for line in calls), calls
