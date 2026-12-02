import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zipfile import ZipFile

from geosql import paths

ROOT = Path(__file__).resolve().parents[1]


class SkillPackagesTest(unittest.TestCase):
    def test_skill_dirs_supports_source_and_wheel_layouts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "geosql"
            for layout in (root / "skills", package / "skills"):
                for name in ("geosql", "ev-benchmark"):
                    folder = layout / name
                    folder.mkdir(parents=True)
                    (folder / "SKILL.md").write_text(name)
                (layout / "not-a-skill").mkdir()
                with mock.patch.object(paths, "PACKAGE_ROOT", package), mock.patch.object(paths, "REPO_ROOT", root):
                    self.assertEqual(paths.skill_dirs(), {name: layout / name for name in ("ev-benchmark", "geosql")})

    def test_zip_build_keeps_each_skill_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(ROOT / "geosql", root / "geosql", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(ROOT / "skills", root / "skills")
            (root / "scripts").mkdir()
            shutil.copyfile(ROOT / "scripts/build_skill_package.py", root / "scripts/build_skill_package.py")
            subprocess.run([sys.executable, str(root / "scripts/build_skill_package.py")], check=True, capture_output=True)
            self.assertEqual({p.name for p in root.glob("*.skill")}, {"geosql.skill", "ev-benchmark.skill"})
            for name in ("geosql", "ev-benchmark"):
                folder = ROOT / "skills" / name
                expected = {f"{name}/SKILL.md": (folder / "SKILL.md").read_bytes()}
                expected.update({f"{name}/{p.relative_to(folder)}": p.read_bytes() for p in (folder / "references").rglob("*") if p.is_file()})
                with ZipFile(root / f"{name}.skill") as archive:
                    self.assertEqual({p: archive.read(p) for p in archive.namelist()}, expected)

    def test_release_prepares_both_archives_and_manifest_versions(self):
        spec = importlib.util.spec_from_file_location("release", ROOT / "scripts/pre_push_main_release.py")
        release = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(release)
        with mock.patch.multiple(
            release, current_branch=mock.Mock(return_value="main"),
            current_head_sha=mock.Mock(return_value="head"), pending_push_head=mock.Mock(return_value=""),
            run_ci_checks=mock.Mock(), run=mock.Mock(), bump_minor_version=mock.Mock(return_value="0.41.0"),
            sync_manifest_versions=mock.Mock(), publish_to_pypi=mock.Mock(), mark_pending_push=mock.Mock(),
            commit_if_needed=mock.Mock(return_value=True),
        ):
            self.assertEqual(release.main(), 1)
            archive_paths = release.commit_if_needed.call_args_list[0].args[0]
            self.assertEqual(set(archive_paths), {"geosql.skill", "ev-benchmark.skill"})
            version_paths = release.commit_if_needed.call_args_list[1].args[0]
            self.assertIn(".claude-plugin/plugin.json", version_paths)
            release.sync_manifest_versions.assert_called_once_with("0.41.0")
