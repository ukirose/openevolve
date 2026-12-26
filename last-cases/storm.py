"""storm.py: a program that keeps starting children is ended from the place of the controller. Counts what stays. Only on a GitHub runner."""
import asyncio, os, subprocess, sys, tempfile, time

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("Only on a GitHub runner.")
import psutil
from openevolve.config import EvaluatorConfig
from openevolve.evaluation_process import end_processes
from openevolve.evaluator import Evaluator

SOURCE = "import subprocess\ndef evaluate(p):\n    while True: subprocess.Popen(['sleep', '4811'])\n"


def children():
    found = subprocess.run(["pgrep", "-f", "^sleep 4811$"], capture_output=True, text=True)
    return [int(pid) for pid in found.stdout.split()]


def main():
    if len(sys.argv) > 1:
        config = EvaluatorConfig(isolation="process", cascade_evaluation=False)
        asyncio.run(Evaluator(config, sys.argv[1]).evaluate_program("x"))
        return
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as file:
        file.write(SOURCE)
    left = []
    for _ in range(6):
        worker = subprocess.Popen([sys.executable, __file__, file.name], stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 20
        while len(children()) < 20 and time.monotonic() < deadline:
            time.sleep(0.05)
        started = len(children())
        end_processes(psutil.Process(worker.pid))
        worker.wait()
        time.sleep(0.7)
        rest = children()
        left.append(f"{len(rest)} of {started}+")
        for pid in rest:
            os.kill(pid, 9)
    print("children left in 6 runs:", ", ".join(left))


if __name__ == "__main__":
    main()
