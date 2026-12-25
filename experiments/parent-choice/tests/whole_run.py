"""One small block without a container: real OpenEvolve, real scorer, fake model, box of the kind "plain".

whole_run.py FOLDER URL     URL of a running fake_model.py
"""

import json
import os
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT))
from settings import child_env


def whole_run(folder: Path, url: str, problem="kissing_number", seed=1, seconds="2") -> Path:
    box = subprocess.Popen([sys.executable, str(KIT / "box.py"), str(folder / "box"), "plain", seconds])
    try:
        out = folder / "results" / "block"
        env = {**os.environ, **child_env(PC_BOX=str(folder / "box"), PC_API_BASE=url)}
        subprocess.run([sys.executable, "-s", str(KIT / "run.py"), problem, str(seed), str(out)], env=env, check=True)
        return out
    finally:
        (folder / "box" / "stop").touch()
        box.wait(10)


if __name__ == "__main__":
    print(
        json.dumps(
            [str(p) for p in sorted(whole_run(Path(sys.argv[1]).resolve(), sys.argv[2]).rglob("*.json*"))], indent=1
        )
    )
