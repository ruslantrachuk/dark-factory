#!/usr/bin/env bash
# Deterministic part of /dark-factory:add <module>: copy a module's files into the project.
# Usage: add-module.sh <module> [--project DIR] [--dry-run]
#   module: on-call (feedback-desk) | monitor (prod-monitor) | release (release-tag) | observability | code-audit
#           | feature-pipeline | factory | agent-codex | coordinator  (a module's directory name works too). `base` is deploy-base.sh.
#
# - Copies ${PLUGIN_ROOT}/templates/<module>/ into the project (default: the git top level of the cwd), does NOT
#   overwrite existing files, reports every skip. The module's MANIFEST.md stays in the plugin. Files under
#   .claude/factory/ (the server's settings, not in git) go to the project's main checkout instead.
# - A module's skill (.agents/skills/<name>/) goes where the project keeps its skills: .agents/skills/ behind the
#   .claude/skills link (Claude Code reads it through the link, Codex directly). A project still on the v23 layout,
#   with a real .claude/skills/ directory, gets the skill there, so Claude Code sees it; /dark-factory:upgrade moves
#   it later. A project with neither gets .agents/skills/ and the link.
# - --dry-run: show what would be copied or skipped, write nothing.
# - Prints the remaining <…> placeholders of the files it copied (a hint list, not a gate).
# Questions, filling the placeholders, the tests, the server units — the /dark-factory:add skill and the
# module's MANIFEST.md ("Setup by /dark-factory:add <module>").

set -euo pipefail

PLUGIN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
usage="Usage: add-module.sh <on-call|monitor|release|observability|code-audit|feature-pipeline|factory|agent-codex|coordinator> [--project DIR] [--dry-run]"

[ $# -ge 1 ] || { echo "${usage}" >&2; exit 2; }
module="$1"
shift
project=""; dry=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry=1 ;;
    --project) [ -n "${2:-}" ] || { echo "✗ --project needs a directory" >&2; exit 2; }; project="$2"; shift ;;
    *) echo "✗ unknown option: $1" >&2; echo "${usage}" >&2; exit 2 ;;
  esac
  shift
done

case "${module}" in
  on-call|feedback-desk) dir="feedback-desk" ;;
  monitor|prod-monitor) dir="prod-monitor" ;;
  release|release-tag) dir="release-tag" ;;
  observability|code-audit|feature-pipeline|factory|coordinator) dir="${module}" ;;
  agent-codex|codex) dir="agent-codex" ;;
  base) echo "✗ base is installed by deploy-base.sh (/dark-factory:add base)" >&2; exit 2 ;;
  *) echo "✗ unknown module: ${module}" >&2; echo "${usage}" >&2; exit 2 ;;
esac

SRC="${PLUGIN_ROOT}/templates/${dir}"
[ -d "${SRC}" ] || { echo "✗ ${SRC} not found" >&2; exit 1; }
if [ -z "${project}" ]; then
  project="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
fi
[ -d "${project}" ] || { echo "✗ ${project} is not a directory" >&2; exit 2; }
project="$(cd "${project}" && pwd)"
# .claude/factory/ holds this server's settings for the project, not in git: they go to the main checkout, where the
# fleet and /dark-factory:feature read them, even when a session runs this from its worktree.
main="$(git -C "${project}" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p' || true)"
main="${main:-${project}}"

echo "Module:  ${module} (templates/${dir})"
echo "Project: ${project}"
[ "${main}" = "${project}" ] || echo "Server files (.claude/factory/): ${main}"
echo

# Where the project keeps its skills (see the header).
skills_layout="agents"
if [ -d "${project}/.claude/skills" ] && [ ! -L "${project}/.claude/skills" ]; then
  skills_layout="v23"
  echo "ℹ️  the project keeps its skills in .claude/skills/ (the v23 layout): a module skill goes there; /dark-factory:upgrade moves them to .agents/skills/"
  echo
fi
link_needed=""
[ "${skills_layout}" = "agents" ] && [ ! -e "${project}/.claude/skills" ] && [ ! -L "${project}/.claude/skills" ] && link_needed=1

copied=0; skipped=0; copied_files=()
while IFS= read -r rel; do
  src_f="${SRC}/${rel}"
  case "${rel}" in
    .claude/factory/*) dst_f="${main}/${rel}" ;;
    .agents/skills/*) if [ "${skills_layout}" = "v23" ]; then rel=".claude/skills/${rel#.agents/skills/}"; fi
                      dst_f="${project}/${rel}" ;;
    *) dst_f="${project}/${rel}" ;;
  esac
  if [ -e "${dst_f}" ]; then
    echo "  SKIP (exists): ${rel}"
    skipped=$((skipped+1))
    continue
  fi
  echo "  COPY: ${rel}"
  if [ -z "${dry}" ]; then
    mkdir -p "$(dirname "${dst_f}")"
    cp -p "${src_f}" "${dst_f}"
    case "${rel}" in *.sh) chmod +x "${dst_f}" ;; esac
    copied_files+=("${dst_f}")
  fi
  copied=$((copied+1))
  case "${rel}" in .agents/skills/*) skill_copied=1 ;; esac
done < <(cd "${SRC}" && find . -type f -not -name MANIFEST.md -not -path '*/__pycache__/*' -not -path '*/node_modules/*' \
  -not -path '*/.pytest_cache/*' -not -name '*.pyc' -not -name '.DS_Store' | sed 's|^\./||' | sort)

if [ -n "${link_needed}" ] && [ -n "${skill_copied:-}" ]; then
  echo "  LINK: .claude/skills -> ../.agents/skills"
  if [ -z "${dry}" ]; then
    mkdir -p "${project}/.claude"
    ln -s ../.agents/skills "${project}/.claude/skills"
  fi
fi

echo
echo "Total: copied ${copied}, skipped ${skipped}$( [ -n "${dry}" ] && echo ' (dry-run, nothing written)' )"

if [ -z "${dry}" ] && [ "${#copied_files[@]}" -gt 0 ]; then
  echo
  echo "Remaining placeholders in the copied files (fill in, see the module's MANIFEST.md):"
  # a letter right after '<' keeps '<<' heredocs out; HTML tags and TypeScript generics may match too — a hint list
  found="$(grep -ln '<[A-Za-z][^>]*>' "${copied_files[@]}" 2>/dev/null | grep -E '\.(md|sh|env|json|yml|yaml|py)$' \
    | sed "s|^${project}/|  |" || true)"
  printf '%s\n' "${found:-  (none)}"
fi

# The coordinator module on Codex: the interactive session starts in the read-only profile. Either order of install
# (coordinator into a project with agent-codex, or agent-codex where the coordinator is on) ends with the lead as the
# top-level default of the project's .codex/config.toml. That file is in git, so every machine's Codex session gets it.
codex_config="${project}/.codex/config.toml"
coordinator_on=""
[ -f "${main}/.claude/factory/coordinator.env" ] && coordinator_on=1
[ "${dir}" = "coordinator" ] && [ -n "${dry}" ] && coordinator_on=1  # the dry run did not write the switch
if [ -n "${coordinator_on}" ] && [ -f "${codex_config}" ] && { [ "${dir}" = "coordinator" ] || [ "${dir}" = "agent-codex" ]; }; then
  echo
  if grep -qx 'default_permissions = "dark-factory-lead"' "${codex_config}"; then
    echo "  Codex: .codex/config.toml already starts in dark-factory-lead"
  elif ! grep -qx '\[permissions.dark-factory-lead\]' "${codex_config}"; then
    echo "  ✗ Codex: .codex/config.toml has no [permissions.dark-factory-lead] profile: add it from the agent-codex"
    echo "    template (the plugin's upgrade notes), then set default_permissions = \"dark-factory-lead\""
  elif grep -qx 'default_permissions = "dark-factory"' "${codex_config}"; then
    echo "  SET: .codex/config.toml default_permissions = \"dark-factory-lead\" (the read-only lead)"
    if [ -z "${dry}" ]; then
      sed -i.bak 's/^default_permissions = "dark-factory"$/default_permissions = "dark-factory-lead"/' "${codex_config}"
      rm -f "${codex_config}.bak"
    fi
  else
    echo "  ✗ Codex: no top-level default_permissions = \"dark-factory\" line in .codex/config.toml: set"
    echo "    default_permissions = \"dark-factory-lead\" by hand"
  fi
fi
