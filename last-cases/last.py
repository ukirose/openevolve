"""last.py CASE...: run a check on the change as it is and with one line broken. Only on a GitHub runner."""
import os, pathlib, subprocess, sys

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("Only on a GitHub runner.")
M, P = "openevolve/evaluation_process.py", "openevolve/process_parallel.py"
PYTEST = [sys.executable, "-m", "pytest", "-q", "-x"]
CASES = {
    "start_time": (M, "self._root.create_time()  # is kept", "pass  # is kept", [*PYTEST, "tests/test_evaluation_process.py", "-k", "timeout_or_a_crash or children_may"]),
    "group": (M, "if group in leaders and group != own_group and process.is_running():", "if False:", [sys.executable, "last-cases/storm.py"]),
    "pool": (P, "        executor.shutdown(wait=False, cancel_futures=True)\n        workers = []", "        workers = []", [*PYTEST, "last-cases/test_review.py", "-k", "no_worker_starts"]),
}
for name in sys.argv[1:]:
    path, old, new, command = CASES[name]
    file = pathlib.Path(path)
    source = file.read_text(encoding="utf-8")
    assert source.count(old) == 1, name
    for state, text in (("as it is", source), ("broken", source.replace(old, new))):
        file.write_text(text, encoding="utf-8")
        try:
            run = subprocess.run(command, capture_output=True, text=True, timeout=240)
            lines = [line for line in run.stdout.splitlines() if line.startswith(("FAILED", "SUBFAIL", "children")) or " passed" in line or " failed" in line]
            print(f"RESULT {sys.platform} {name}, {state}: exit {run.returncode}. {' | '.join(lines)[:300] or run.stderr[-300:]}", flush=True)
        except subprocess.TimeoutExpired:
            print(f"RESULT {sys.platform} {name}, {state}: no end after 240 s", flush=True)
    file.write_text(source, encoding="utf-8")
