#!/usr/bin/env python3
"""Build one .skill package for each skill."""

import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from geosql.paths import skill_dirs

for name, folder in skill_dirs().items():
    out = ROOT / f"{name}.skill"
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as zf:
        zf.write(folder / "SKILL.md", arcname=f"{name}/SKILL.md")
        references = folder / "references"
        if references.is_dir():
            for path in sorted(references.rglob("*")):
                if path.is_file():
                    zf.write(path, arcname=f"{name}/references/{path.relative_to(references)}")
    print(f"Built {out}")
