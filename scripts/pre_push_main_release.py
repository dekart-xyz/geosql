#!/usr/bin/env python3
"""Pre-push release helper for main branch.

Behavior on push to main:
1) Rebuild skill packages and commit if changed
2) Bump minor version in pyproject.toml and commit
3) Build + publish to PyPI via twine
4) Exit non-zero so user re-runs push with the new commits
"""

from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"
MARKETPLACE_MANIFEST = ROOT / ".claude-plugin" / "marketplace.json"
PLUGIN_MANIFEST = ROOT / ".claude-plugin" / "plugin.json"
SKILL_BUILDER = ROOT / "scripts" / "build_skill_package.py"
PENDING_PUSH_MARKER = ROOT / ".git" / "geosql_release_pending_push"


def run(cmd, check=True, capture=False):
    kwargs = {"cwd": str(ROOT), "text": True}
    if capture:
        kwargs["capture_output"] = True
    result = subprocess.run(cmd, **kwargs)
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, cmd)
    return result


def git_output(cmd):
    result = run(cmd, capture=True)
    return (result.stdout or "").strip()


def has_changes(paths):
    args = ["git", "status", "--porcelain", "--", *paths]
    out = git_output(args)
    return bool(out)


def commit_if_needed(paths, message):
    if not has_changes(paths):
        return False
    run(["git", "add", "--", *paths])
    run(["git", "commit", "-m", message])
    return True


def bump_minor_version():
    text = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"(\d+)\.(\d+)\.(\d+)"\s*$', text, re.MULTILINE)
    if not match:
        raise RuntimeError("Could not find [project].version in pyproject.toml")
    major, minor, _patch = map(int, match.groups())
    new_version = f"{major}.{minor + 1}.0"
    updated = re.sub(
        r'^version\s*=\s*"\d+\.\d+\.\d+"\s*$',
        f'version = "{new_version}"',
        text,
        count=1,
        flags=re.MULTILINE,
    )
    PYPROJECT.write_text(updated, encoding="utf-8")
    return new_version


def read_version():
    text = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"(\d+\.\d+\.\d+)"\s*$', text, re.MULTILINE)
    if not match:
        raise RuntimeError("Could not read [project].version from pyproject.toml")
    return match.group(1)


def sync_manifest_versions(version):
    """Sync the marketplace and plugin manifest versions to the package version."""
    changed = []

    if MARKETPLACE_MANIFEST.exists():
        data = json.loads(MARKETPLACE_MANIFEST.read_text(encoding="utf-8"))
        plugins = data.get("plugins")
        if isinstance(plugins, list):
            updated = False
            for plugin in plugins:
                if isinstance(plugin, dict) and plugin.get("name") == "geosql":
                    if plugin.get("version") != version:
                        plugin["version"] = version
                        updated = True
            if updated:
                MARKETPLACE_MANIFEST.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                changed.append(str(MARKETPLACE_MANIFEST.relative_to(ROOT)))

    if PLUGIN_MANIFEST.exists():
        data = json.loads(PLUGIN_MANIFEST.read_text(encoding="utf-8"))
        if data.get("version") != version:
            data["version"] = version
            PLUGIN_MANIFEST.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            changed.append(str(PLUGIN_MANIFEST.relative_to(ROOT)))

    return changed


def current_branch():
    return git_output(["git", "rev-parse", "--abbrev-ref", "HEAD"])


def current_head_sha():
    return git_output(["git", "rev-parse", "HEAD"])


def pending_push_head():
    if not PENDING_PUSH_MARKER.exists():
        return ""
    return PENDING_PUSH_MARKER.read_text(encoding="utf-8").strip()


def mark_pending_push(head_sha):
    PENDING_PUSH_MARKER.write_text(f"{head_sha}\n", encoding="utf-8")


def clear_pending_push():
    if PENDING_PUSH_MARKER.exists():
        PENDING_PUSH_MARKER.unlink()


def publish_to_pypi():
    run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", "build", "twine"])
    # Ensure we only upload fresh artifacts for the current version.
    dist_dir = ROOT / "dist"
    if dist_dir.exists():
        for path in dist_dir.glob("*"):
            if path.is_file():
                path.unlink()
    run([sys.executable, "-m", "build"])
    version = read_version()
    dist_files = sorted(glob.glob(str(dist_dir / f"geosql-{version}*")))
    if not dist_files:
        raise RuntimeError(f"No dist artifacts found for geosql-{version}")
    token = (os.environ.get("PYPI_API_TOKEN") or "").strip()
    cmd = [sys.executable, "-m", "twine", "upload", *dist_files]
    if token:
        cmd.extend(["-u", "__token__", "-p", token])
    run(cmd)


def run_ci_checks():
    """Run local CI checks before release automation."""
    print("[pre-push] running CI checks...")
    # 1) Syntax/import check for package and scripts.
    run([sys.executable, "-m", "compileall", "-q", "geosql", "scripts"])
    # 2) Host unit tests.
    run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"])
    # 3) Installer E2E in its required Docker environment.
    run(["make", "test-installer-e2e"])
    # 4) CLI entrypoint smoke check.
    run([sys.executable, "-m", "geosql.cli", "--help"])
    # 5) Skill package must be buildable.
    run([sys.executable, str(SKILL_BUILDER)])
    print("[pre-push] CI checks passed")


def main():
    try:
        branch = current_branch()
    except Exception:
        return 0

    if branch != "main":
        return 0

    # After a successful release run, the hook blocks one push on purpose.
    # Allow the immediate retry push to pass through unchanged.
    pending = pending_push_head()
    head = current_head_sha()
    if pending and pending == head:
        clear_pending_push()
        print("[pre-push] release already prepared for current HEAD; allowing push.")
        return 0
    if pending and pending != head:
        clear_pending_push()

    run_ci_checks()

    print("[pre-push] main branch detected: running release steps...")

    # 1) Build .skill and commit if changed
    run([sys.executable, str(SKILL_BUILDER)])
    skill_committed = commit_if_needed(["geosql.skill", "ev-benchmark.skill"], "chore(skill): rebuild skill packages")
    if skill_committed:
        print("[pre-push] committed updated skill packages")

    # 2) Bump minor version, sync marketplace manifest, and commit separately
    new_version = bump_minor_version()
    sync_manifest_versions(new_version)
    version_committed = commit_if_needed(
        ["pyproject.toml", ".claude-plugin/marketplace.json", ".claude-plugin/plugin.json"],
        f"chore(release): bump version to {new_version}",
    )
    if version_committed:
        print(f"[pre-push] committed version bump -> {new_version}")

    # 3) Publish
    publish_to_pypi()
    print("[pre-push] published to PyPI")

    # 4) Abort this push so next push includes new commits
    mark_pending_push(current_head_sha())
    print("[pre-push] release commits created. Push is intentionally stopped because new release commits were created. Run `git push` once more, or use `./scripts/release_and_push.sh` for one command.")
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        print(f"[pre-push] command failed: {' '.join(exc.cmd)}", file=sys.stderr)
        raise SystemExit(exc.returncode)
    except Exception as exc:
        print(f"[pre-push] error: {exc}", file=sys.stderr)
        raise SystemExit(1)
