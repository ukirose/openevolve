"""Stands as evaluator.py in the folder of a run, next to the untouched shipped evaluator as scorer.py.

The box runs the program and hands back what its function returned, as JSON. The shipped scorer then judges a
stand-in program that returns exactly this. So the program and its judge never share a process.
"""

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

RUN = Path(__file__).resolve().parent
sys.path.insert(0, os.environ["PC_KIT"])
from settings import MOST_SCORE, PROGRAM_SECONDS, SCORER_SECONDS, TOO_GOOD, child_env

BOX = Path(os.environ["PC_BOX"])
CALL = re.search(r"program\.(\w+)\(\)", (RUN / "scorer.py").read_text()).group(1)
RUNNER_ERROR = "RUNNER ERROR"  # analyse.py counts these against the runner, not against the program
STAND_IN = "import json\ndef {call}():\n    return json.loads({text!r})\n"
SCORE = (
    "import json, sys; sys.path.insert(0, sys.argv[1]); import scorer; "
    "r = scorer.evaluate(sys.argv[2]); print(); print(json.dumps(r))"
)


def failed(why: str) -> dict:
    return {"combined_score": 0.0, "error": why}


def ask_box(code: str) -> dict:
    name = uuid.uuid4().hex
    part, question, reply = (BOX / f"{name}.{end}" for end in ("new", "ask", "answer"))
    part.write_text(json.dumps({"code": code, "call": CALL}))
    part.rename(question)
    end = time.monotonic() + 4 * PROGRAM_SECONDS
    while not reply.exists():
        if time.monotonic() > end:
            return {"broken": "the box did not answer"}
        time.sleep(0.02)
    result = json.loads(reply.read_text())
    reply.unlink()
    (BOX / f"{name}.taken").unlink(missing_ok=True)
    return result


def score(returned) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        stand_in = Path(folder) / f"answer_{uuid.uuid4().hex}.py"
        stand_in.write_text(STAND_IN.format(call=CALL, text=json.dumps(returned)))
        try:
            p = subprocess.run(
                [sys.executable, "-s", "-P", "-c", SCORE, str(RUN), str(stand_in)],
                capture_output=True, text=True, timeout=SCORER_SECONDS, cwd=folder, env=child_env(),
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            return failed(f"the answer could not be checked in {SCORER_SECONDS} s")
    if p.returncode or not p.stdout.strip():
        return failed(f"the answer could not be checked: {p.stderr[-200:]}")
    return json.loads(p.stdout.strip().splitlines()[-1])


def evaluate(program_path: str) -> dict:
    result = ask_box(Path(program_path).read_text())
    if "broken" in result:
        return failed(f"{RUNNER_ERROR}: {result['broken']}")
    try:
        said = json.loads(result["text"])
        if not isinstance(said, dict) or not set(said) <= {"returned", "error"} or not said:
            raise ValueError
    except (ValueError, RecursionError):
        if result["stopped"]:
            return failed(f"stopped after {PROGRAM_SECONDS} s")
        return failed(f"the program ended without a result (exit {result['exit']})")
    if "error" in said:
        return failed(str(said["error"])[:500])
    metrics = score(said["returned"])
    value = metrics.get("combined_score")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return failed("the score is not a finite number")
    if value > MOST_SCORE:
        return failed(TOO_GOOD)
    if "error" not in metrics:
        metrics["eval_time"] = result["seconds"]
    return metrics
