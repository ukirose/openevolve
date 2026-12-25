"""One block: all arms side by side on one problem with one seed. Runs inside awf.

run.py PROBLEM SEED OUT       starts one process for each arm of RUN.json and waits for all
run.py PROBLEM SEED OUT ARM   one arm
"""

import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from settings import HERE, MAX_TOKENS, MODEL, PROBLEMS, call_limit, child_env, code_hash, load_run

sys.path.insert(1, str(HERE.parents[1]))  # this OpenEvolve, not an installed one
from client import LIMIT, LOG, NAME, make_client


def configure(problem: str, arm: str, seed: int, calls: int, api_base: str, out: Path):
    """The shipped config with the changes that are the same in all arms, then the one change of the arm"""
    from openevolve.config import Config

    config = Config.from_yaml(PROBLEMS / problem / "config.yaml")
    config.max_iterations = calls
    config.random_seed = seed  # not under database:, the controller overwrites that one
    config.evolution_trace.enabled = True
    config.evolution_trace.include_code = True
    config.evolution_trace.include_failures = True
    config.evolution_trace.output_path = str(out / "trace.jsonl")
    [model] = config.llm.models
    model.name = MODEL
    model.api_base = api_base
    model.api_key = "held-by-the-sidecar"
    model.temperature = 1.0  # the API refuses less for this model, and refuses top_p next to it
    model.top_p = None
    model.max_tokens = MAX_TOKENS
    model.timeout = 300
    model.init_client = make_client
    strategy = None
    if arm == "C":
        config.database.archive_size = 15
    if arm == "W":
        from parents import weighted_parents

        strategy = weighted_parents(seed)
    return config, strategy


def one_arm(problem: str, seed: int, out: Path, arm: str) -> None:
    from openevolve.controller import OpenEvolve

    calls = load_run()["calls"]
    config, strategy = configure(problem, arm, seed, calls, os.environ["PC_API_BASE"], out)
    asyncio.run(
        OpenEvolve(
            initial_program_path=str(out / "initial_program.py"),
            evaluation_file=str(out / "evaluator.py"),
            config=config,
            output_dir=str(out / "openevolve"),
            population_strategy=strategy,
        ).run()
    )


def block(problem: str, seed: int, out: Path) -> None:
    run = load_run()
    started, processes, code_of_all = time.time(), {}, code_hash()

    def note(arm: str, code) -> None:
        about = {
            "stage": run["stage"], "backend": run["backend"], "problem": problem, "seed": seed, "arm": arm,
            "calls": run["calls"], "exit": code, "started": started, "seconds": round(time.time() - started),
            "python": platform.python_version(), "commit": os.environ.get("PC_COMMIT", ""),
            "code": code_of_all,
        }  # fmt: skip
        (out / arm / "run.json").write_text(json.dumps(about, indent=1))

    for arm in run["arms"]:
        folder = out / arm
        folder.mkdir(parents=True)
        shutil.copy(PROBLEMS / problem / "initial_program.py", folder)
        shutil.copy(PROBLEMS / problem / "evaluator.py", folder / "scorer.py")
        shutil.copy(HERE / "evaluator.py", folder)
        env = child_env(
            PYTHONPATH=f"{HERE}{os.pathsep}{HERE.parents[1]}",
            PC_KIT=str(HERE), PC_BOX=os.environ["PC_BOX"],
            PC_API_BASE=os.environ.get("PC_API_BASE") or os.environ["ANTHROPIC_BASE_URL"] + "/v1",
            **{
                LOG: str(folder / "calls.jsonl"),
                LIMIT: str(call_limit(run["calls"])),
                NAME: f"{problem}/{seed}/{arm}",
            },
        )  # fmt: skip
        with open(folder / "log.txt", "w") as log:
            processes[arm] = subprocess.Popen(
                [sys.executable, "-s", __file__, problem, str(seed), str(folder), arm],
                env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            )  # fmt: skip
        note(arm, None)  # stays like this when the job dies, and then the run is invalid
    while processes:
        for arm, process in list(processes.items()):
            if process.poll() is not None:
                note(arm, process.returncode)
                print(f"{problem} seed {seed} arm {arm}: exit {process.returncode}", flush=True)
                del processes[arm]
        time.sleep(0.5)


if __name__ == "__main__":
    problem, seed, out = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]).resolve()
    one_arm(problem, seed, out, sys.argv[4]) if len(sys.argv) > 4 else block(problem, seed, out)
