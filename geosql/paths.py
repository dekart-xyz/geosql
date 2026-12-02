"""Locate the skills shipped with GeoSQL."""

from __future__ import annotations

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_ROOT.parent


def skill_dirs() -> dict[str, Path]:
    """Return skill folders from the wheel, or the source checkout."""
    root = PACKAGE_ROOT / "skills"
    if not root.is_dir():
        root = REPO_ROOT / "skills"
    return {folder.name: folder for folder in sorted(root.iterdir()) if (folder / "SKILL.md").is_file()}
