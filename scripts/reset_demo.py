from __future__ import annotations

import shutil
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    targets = [root / "artifacts", root / "data" / "url_shortener.db"]
    for target in targets:
        resolved = target.resolve()
        if root.resolve() not in resolved.parents:
            raise RuntimeError(f"refusing to remove path outside workspace: {resolved}")
        if target.is_dir():
            shutil.rmtree(target)
            print(f"removed {target.relative_to(root)}")
        elif target.exists():
            target.unlink()
            print(f"removed {target.relative_to(root)}")
    (root / "artifacts").mkdir(exist_ok=True)


if __name__ == "__main__":
    main()
