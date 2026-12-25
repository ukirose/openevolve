"""What the workflow asks before it starts.

plan.py matrix               the blocks of RUN.json for $GITHUB_OUTPUT. Fails when RUN.json is not allowed
plan.py awf FOLDER [TURNS]   writes the config of awf, with the limits of one block, to FOLDER/awf.json
"""

import json
import sys
from pathlib import Path

from settings import CREDITS_PER_RUN, MODEL, call_limit, load_run

FAKE = "http://host.docker.internal:18080"


def matrix(run: dict) -> list[dict]:
    return [
        {"problem": p, "seed": s, "name": f"{p.replace('/', '-')}-{s}"} for s in run["seeds"] for p in run["problems"]
    ]


def awf_config(run: dict, folder: Path, turns: int = 0) -> dict:
    fake = run["backend"] == "fake"
    return {
        "network": {"allowDomains": ["host.docker.internal" if fake else "api.anthropic.com"], "isolation": True},
        "apiProxy": {
            "maxTurns": turns or len(run["arms"]) * call_limit(run["calls"]),
            "maxAiCredits": len(run["arms"]) * CREDITS_PER_RUN,
            "maxPermissionDenied": 5,
            "allowedModels": [MODEL],
            "modelFallback": {"enabled": False},
            "steering": {"budget": False},  # awf must not write into our prompts
            "targets": {"anthropic": {"authScheme": "Bearer", **({"host": FAKE} if fake else {})}},
        },
        "logging": {"proxyLogsDir": str(folder.resolve())},
        **({"security": {"enableHostAccess": True, "allowHostPorts": "18080"}} if fake else {}),
    }


if __name__ == "__main__":
    run = load_run()
    if sys.argv[1] == "matrix":
        blocks = matrix(run)
        if len(blocks) > 256:
            raise SystemExit("GitHub allows 256 jobs")
        print(f"backend={run['backend']}")
        print(f"earlier={' '.join(map(str, run.get('earlier_runs', [])))}")
        print(f"inheritance={run.get('fake_inheritance', 0.5)}")
        print(f"matrix={json.dumps(blocks)}")
    else:
        folder = Path(sys.argv[2])
        folder.mkdir(parents=True, exist_ok=True)
        config = awf_config(run, folder / "logs", *map(int, sys.argv[3:]))
        (folder / "awf.json").write_text(json.dumps(config, indent=1))
