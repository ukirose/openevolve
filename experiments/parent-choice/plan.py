"""What the workflow asks before it starts.

plan.py matrix               the blocks of RUN.json for $GITHUB_OUTPUT. Fails when RUN.json is not allowed, or when a
                             run with the real model could start without a click of a person or
                             without a green selfcheck of this code
plan.py awf FOLDER [TURNS]   writes the config of awf, with the limits of one block, to FOLDER/awf.json
                             TURNS is for the selfcheck, which never calls the real model
plan.py code                 the hash of the code, for FROZEN.txt
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from settings import CREDITS_PER_RUN, MODEL, call_limit, code_hash, load_run

FAKE = "http://host.docker.internal:18080"
ENVIRONMENT = "anthropic"  # the same name stands in the job claude of the workflow
SELFCHECKED = "selfcheck-green-"


def matrix(run: dict) -> list[dict]:
    return [
        {"problem": p, "seed": s, "name": f"{p.replace('/', '-')}-{s}"} for s in run["seeds"] for p in run["problems"]
    ]


def awf_config(run: dict, folder: Path, turns: int = 0) -> dict:
    fake = run["backend"] == "fake" or turns > 0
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


def github(path: str) -> dict:
    """What the API of GitHub says about this repository. Empty when it does not answer or knows no such thing"""
    done = subprocess.run(["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"], capture_output=True)
    return json.loads(done.stdout) if done.returncode == 0 else {}


def refuse_repeat() -> None:
    """A rerun spends again, and GitHub starts it without a new commit of RUN.json"""
    if os.environ.get("GITHUB_RUN_ATTEMPT") != "1":
        raise SystemExit("A run with the real model is never rerun. Commit a new RUN.json with a new calls_before.")


def refuse_without_approval() -> None:
    """GitHub creates a missing environment without any rule when a job names it. Then nobody would be asked."""
    environment = github(f"environments/{ENVIRONMENT}")
    rules = {rule["type"]: rule for rule in environment.get("protection_rules", [])}
    if not rules.get("required_reviewers", {}).get("reviewers"):
        raise SystemExit(f"The environment {ENVIRONMENT} has no required reviewer, or cannot be read.")
    # "Protected branches only" lets every branch pass in a repository without a protected branch
    chosen = (environment.get("deployment_branch_policy") or {}).get("custom_branch_policies")
    if "branch_policy" not in rules or not chosen:
        raise SystemExit(f"The environment {ENVIRONMENT} has no rule that names its branches.")


def refuse_unchecked_code() -> None:
    """The job selfcheck leaves an artifact named after the hash of the code when every wall held. GitHub keeps it 90 days."""
    found = github(f"actions/artifacts?per_page=100&name={SELFCHECKED}{code_hash()}").get("artifacts", [])
    # A pull request of a stranger can leave artifacts here too. Its run has another head repository
    ours = [a for a in found if a["workflow_run"]["head_repository_id"] == a["workflow_run"]["repository_id"]]
    if all(a["expired"] for a in ours):
        raise SystemExit(
            'No selfcheck of exactly this code was green in the last 90 days. Run it with "backend": "fake" first.'
        )


if __name__ == "__main__":
    if sys.argv[1] == "code":
        print(code_hash())
        sys.exit()
    run = load_run()
    if run["backend"] == "anthropic":
        refuse_repeat()
    if sys.argv[1] == "matrix":
        if run["backend"] == "anthropic":
            refuse_without_approval()
            refuse_unchecked_code()
        blocks = matrix(run)
        if len(blocks) > 256:
            raise SystemExit("GitHub allows 256 jobs")
        print(f"backend={run['backend']}")
        print(f"selfchecked={SELFCHECKED}{code_hash()}")
        print(f"earlier={' '.join(map(str, run.get('earlier_runs', [])))}")
        print(f"inheritance={run.get('fake_inheritance', 0.5)}")
        print(f"matrix={json.dumps(blocks)}")
    else:
        folder = Path(sys.argv[2])
        folder.mkdir(parents=True, exist_ok=True)
        config = awf_config(run, folder / "logs", *map(int, sys.argv[3:]))
        (folder / "awf.json").write_text(json.dumps(config, indent=1))
