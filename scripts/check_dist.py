"""Check that a built wheel and sdist both carry the MIT and the GPL licence files.

Usage: python scripts/check_dist.py DIST_DIR
"""

import sys
import tarfile
import zipfile
from pathlib import Path

REQUIRED = ("LICENSE", "LICENSES/GPL-3.0-or-later.txt")


def main(dist: Path) -> int:
    wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        print(f"expected one wheel and one sdist in {dist}, found {wheels + sdists}")
        return 1
    with zipfile.ZipFile(wheels[0]) as z:
        wheel_names = z.namelist()
    with tarfile.open(sdists[0]) as t:
        sdist_names = t.getnames()
    missing = [
        f"wheel: {r}"
        for r in REQUIRED
        if not any(n.endswith(f".dist-info/licenses/{r}") for n in wheel_names)
    ]
    missing += [f"sdist: {r}" for r in REQUIRED if not any(n.endswith(f"/{r}") for n in sdist_names)]
    for line in missing:
        print(f"missing {line}")
    if not missing:
        print(f"ok: {wheels[0].name} and {sdists[0].name} carry {', '.join(REQUIRED)}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
