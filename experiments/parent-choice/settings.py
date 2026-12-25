"""What every arm shares, and the reader of RUN.json. Nothing here depends on the arm except ARMS itself."""

import hashlib
import json
import math
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBLEMS = HERE.parents[1] / "examples" / "alphaevolve_math_problems"

MODEL = "claude-haiku-5-5"
MAX_TOKENS = 16000
PROGRAM_SECONDS = 30  # a program is killed after this time
SCORER_SECONDS = 30  # the shipped scorer gets its own limit, because its work grows with the answer
CREDITS_PER_RUN = 150  # 1 AI credit of awf is $0.01. The dearest possible run costs about $1.10
STUDY_CALLS = 13000
MOST_SCORE = 1.001  # 1.0 is the best known value of each problem. Above this a scorer was fooled, or it is a record
TOO_GOOD = "better than the best known value, check by hand"

ARMS = ("S", "W", "C")  # shipped, weighted parent rule, archive_size 15

SCOUT = ("heilbronn_triangle", "hexagon_packing/11", "kissing_number")
SPARE = "heilbronn_convex/14"  # replaces one scout problem that is too easy or too hard
KEPT_ASIDE = ("heilbronn_convex/13", "hexagon_packing/12")
STAGES = {  # stage: (arms, problems, seeds) that the plan allows
    "scout": (("S",), SCOUT + (SPARE,), (201,)),
    "compare": (("S", "W"), SCOUT + (SPARE,), tuple(range(1, 11))),
    "confirm": (ARMS, KEPT_ASIDE, tuple(range(101, 111))),
}


def call_limit(calls: int) -> int:
    """Requests that one run may send: its iterations and a tenth for repeated ones"""
    return calls + math.ceil(calls / 10)


def load_run(path=HERE / "RUN.json") -> dict:
    """RUN.json, checked. A paid run must be one that the plan describes."""
    run = json.loads(Path(path).read_text())
    wanted = {"stage", "arms", "problems", "seeds", "calls", "backend"}
    optional = {"fake_inheritance", "calls_before", "earlier_runs", "most_dollars"}
    if not wanted <= set(run) <= wanted | optional:
        raise ValueError(f"RUN.json needs {sorted(wanted)} and may have {sorted(optional)}")
    if run["backend"] not in ("fake", "anthropic"):
        raise ValueError("backend is fake or anthropic")
    if run["stage"] not in STAGES:
        raise ValueError(f"stage is one of {list(STAGES)}")
    if type(run["calls"]) is not int or not 1 <= run["calls"] <= 100:
        raise ValueError("calls is a whole number from 1 to 100")
    for key in ("arms", "problems", "seeds"):
        if not run[key] or len(set(run[key])) != len(run[key]):
            raise ValueError(f"{key} is a list without repeats")
    if not set(run["arms"]) <= set(ARMS):
        raise ValueError(f"arms are {ARMS}")
    if any(type(seed) is not int for seed in run["seeds"]):
        raise ValueError("seeds are whole numbers")
    if not all(type(i) is int for i in run.get("earlier_runs", [])):
        raise ValueError("earlier_runs are numbers of workflow runs")
    if not isinstance(run.get("fake_inheritance", 0.5), (int, float)) or not 0 <= run.get("fake_inheritance", 0.5) <= 1:
        raise ValueError("fake_inheritance is a number from 0 to 1")
    known = SCOUT + (SPARE,) + KEPT_ASIDE
    if not set(run["problems"]) <= set(known):
        raise ValueError(f"problems are {known}")
    if run["backend"] == "anthropic":
        if type(run.get("calls_before")) is not int or run["calls_before"] < 0:
            raise ValueError("a paid run needs calls_before, the calls that the study already used")
        for key, allowed in zip(("arms", "problems", "seeds"), STAGES[run["stage"]]):
            if not set(run[key]) <= set(allowed):
                raise ValueError(f"the plan allows for stage {run['stage']} only {key} {allowed}")
        total = run["calls_before"] + most_calls(run)
        if total > STUDY_CALLS:
            raise ValueError(f"this could reach {total} calls, the study ends at {STUDY_CALLS}")
        agreed, dollars = run.get("most_dollars"), number_of_runs(run) * CREDITS_PER_RUN / 100
        if type(agreed) not in (int, float) or not dollars <= agreed < math.inf:
            raise ValueError(f"awf lets this spend ${dollars:.2f}. A paid run needs most_dollars of at least that")
    return run


def code_hash(root: Path = HERE.parents[1]) -> str:
    """One hash over everything that can change a result: this kit, its workflow, OpenEvolve and the problems.

    A commit says less, because every stage starts with a new commit of RUN.json. RUN.json, FROZEN.txt, the README and the
    tests are left out.
    """
    kit, problems = (root / folder.relative_to(HERE.parents[1]) for folder in (HERE, PROBLEMS))
    files = [
        *kit.glob("*.py"),
        kit / "block.sh",
        kit / "requirements.txt",
        root / ".github/workflows/parent-choice.yml",
    ]
    files += [p for top in (root / "openevolve", problems) for p in top.rglob("*") if p.is_file()]
    names = {p.relative_to(root).as_posix(): p for p in files if "__pycache__" not in p.parts and p.name != ".DS_Store"}
    total = hashlib.sha256()
    for name in sorted(names):
        total.update(f"{name} {hashlib.sha256(names[name].read_bytes()).hexdigest()}\n".encode())
    return total.hexdigest()


def number_of_runs(run: dict) -> int:
    return len(run["problems"]) * len(run["seeds"]) * len(run["arms"])


def most_calls(run: dict) -> int:
    return number_of_runs(run) * call_limit(run["calls"])


def child_env(**extra: str) -> dict:
    """A small environment for a process of ours: one thread, fixed hash seed, no inherited names"""
    import sys

    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LD_LIBRARY_PATH": sys.base_prefix + "/lib",
    }
    for name in ("OMP", "OPENBLAS", "MKL", "NUMEXPR"):
        env[f"{name}_NUM_THREADS"] = "1"
    for name in ("HOME", "TMPDIR"):
        if name in os.environ:
            env[name] = os.environ[name]
    return {**env, **extra}
