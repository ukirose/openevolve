"""run.py TREE ISOLATION REPEATS CASE...: the real command line with two bad programs in 24. One line per run.

With isolation "process" every run has to pass, and the script ends with 1 when one does not.
"""
import faulthandler, glob, json, os, random, re, shutil, signal, socket, subprocess, sys, tempfile, time

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("This stops processes. Run it only on a GitHub runner.")

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
GROW = "k = []\n    for i in range(30): k.append(bytearray(b'x') * (100 << 20)); time.sleep(0.1)\n    return dict(combined_score=1.0)"
PROGRAMS = {
    "good": "def go():\n    return dict(combined_score=1.0)",
    "sigkill": "import os, signal\ndef go(): os.kill(os.getpid(), getattr(signal, 'SIGKILL', signal.SIGTERM))",
    "abort": "import os\ndef go(): os.abort()",
    "sysexit": "import sys as s\ndef go(): s.exit(3)",
    "loop": "import math\ndef go():\n    while True: pass",
    "gil": "import cmath\ndef go(): return sum(range(10**13))",
    "child": "import subprocess, sys\ndef go(): subprocess.run([sys.executable, '-c', 'import time; time.sleep(4802)'], start_new_session=True)",
    "memory": "import time, resource\ndef go():\n    " + GROW,
    "memory_child": "import subprocess, sys\ndef go(): subprocess.run([sys.executable, '-c', 'import time; x = bytearray(b\"x\") * (900 << 20); time.sleep(20)'], start_new_session=True)",
}
REASON = {
    "sigkill": "ended with", "abort": "ended with", "memory": "memory", "memory_child": "memory",
}


def ours(mark):
    """Living processes of this run, by a mark in their environment."""
    found = []
    for process in psutil.process_iter():
        try:
            if process.environ().get("LINUX_CASE") != mark or process.status() == psutil.STATUS_ZOMBIE:
                continue
            command = " ".join(process.cmdline())
        except (psutil.Error, OSError):
            continue
        if "fake_server.py" not in command:
            found.append((process.pid, command[-90:]))
    return found


def bystander():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])


def run(tree, isolation, case):
    stop = {"sigint": signal.SIGINT, "sigterm": signal.SIGTERM}.get(case)
    one_task = case.startswith("one_task_")
    name = "loop" if stop else case.replace("one_task_", "")
    iters = 200 if stop else 12 if one_task else 24
    folder = tempfile.mkdtemp(prefix=f"{case}-")
    faulthandler.dump_traceback_later(100, exit=True)  # where this script stands, if it hangs itself
    mark = os.path.basename(folder)
    with open(f"{folder}/bad.py", "w") as f:
        f.write(PROGRAMS[name])
    process = isolation == "process"
    lines = [
        f"max_iterations: {iters}", "checkpoint_interval: 5", "diff_based_evolution: false",
        "max_tasks_per_child: 1" if one_task else "",
        "llm: {primary_model: fake, api_base: 'http://127.0.0.1:1/v1', temperature: 0.7}",
        "database: {num_islands: 2, population_size: 100}",
        "evaluator:", "  timeout: 3", "  max_retries: 0", "  cascade_evaluation: false",
        "  parallel_evaluations: 2",
        "  isolation: process" if process else "",
        "  memory_limit_mb: 500" if process and name.startswith("memory") else "",
    ]
    with open(f"{folder}/c.yaml", "w") as f:
        f.write("\n".join(line for line in lines if line) + "\n")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    which = list(range(4, 200, 4)) if stop else [4, 8] if one_task else [8, 12]
    env = {**os.environ, "REPLY_DELAY": "0.5" if stop else "0"}
    server = subprocess.Popen(
        [sys.executable, f"{HERE}/fake_server.py", str(port), f"{folder}/bad.py", json.dumps(which)], env=env
    )
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 1).close()
            break
        except OSError:
            time.sleep(0.05)
    os.makedirs(f"{folder}/tmp")
    strangers = [bystander()]
    env = {
        **os.environ, "PYTHONPATH": tree, "OPENAI_API_KEY": "test", "OMP_NUM_THREADS": "1",
        "TMPDIR": f"{folder}/tmp", "LINUX_CASE": os.path.basename(folder),
    }
    log = open(f"{folder}/log", "wb")
    begin = time.time()
    p = subprocess.Popen(
        [sys.executable, "-X", "faulthandler", "-m", "openevolve.cli", f"{HERE}/initial_program.py", f"{HERE}/evaluator.py",
         "--config", f"{folder}/c.yaml", "--output", f"{folder}/o", "--api-base", f"http://127.0.0.1:{port}/v1"],
        env=env, cwd=folder, stdout=log, stderr=log, start_new_session=True,
    )
    time.sleep(1)
    strangers.append(bystander())
    if stop:
        while "Iteration 1: Program" not in open(f"{folder}/log", encoding="utf-8", errors="replace").read() and time.time() - begin < 30:
            time.sleep(0.05)
        time.sleep(random.random() * 2)
        if p.poll() is None:
            os.kill(p.pid, stop)
        stopped = time.time()
    try:
        code = p.wait(20 if stop else 60)
    except subprocess.TimeoutExpired:
        code = "STILL RUNNING"
        p.send_signal(signal.SIGABRT if os.name == "posix" else signal.SIGTERM)  # with faulthandler this writes where every thread stands
        time.sleep(2)
        now = open(f"{folder}/log", encoding="utf-8", errors="replace").read()
        print("HANG", now[now.find("Fatal Python error"):][:7000] if "Fatal Python error" in now else now[-2500:], flush=True)
    took = time.time() - (stopped if stop else begin)
    time.sleep(2)
    left = ours(mark)
    for pid, _ in left:
        try:
            psutil.Process(pid).kill()
        except psutil.Error:
            pass
    alive = sum(stranger.poll() is None for stranger in strangers)
    for stranger in strangers:
        stranger.kill()
        stranger.wait()
    server.kill()
    server.wait()
    text = open(f"{folder}/log", encoding="utf-8", errors="replace").read()
    evaluated = len(set(re.findall(r"Iteration (\d+): Program", text)))
    # Every evaluated program has one "Metrics" line. A checkpoint would miss the programs after it.
    failed = len(re.findall(r"INFO - Metrics: error=0\.0000", text))
    # Did a later prompt build on a bad program, and did it name the reason?
    bad_ids = re.findall(r"Iteration \d+: Program (\S+) .*\n.*INFO - Metrics: error=0\.0000", text)
    parents = [i for i in bad_ids if f"(parent: {i})" in text]
    prompts = open(f"{folder}/prompts", encoding="utf-8", errors="replace").read()
    told = REASON.get(name, "") in prompts
    timeouts = text.count("Evaluation timed out")
    blocked = "Graceful shutdown requested" in text and "canceling remaining" not in text
    if stop:
        good = code != "STILL RUNNING" and took < 15 and not left
    else:
        good = code == 0 and evaluated == iters and not left and (name == "good" or failed == 2) and (told or not parents or name not in REASON)
    good = good and alive == 2
    print(
        f"{'ok  ' if good else 'FAIL'} {case:14} exit {code} in {took:.1f} s, evaluated {evaluated} of {iters}, "
        f"bad programs with an error {failed}, bad programs that became a parent {len(parents)}, "
        f"reason in a prompt {told if name in REASON else '-'}, blocked in the signal handler {blocked if stop else '-'}, timeouts {timeouts}, bystanders alive {alive} of 2, left {len(left)}",
        flush=True,
    )
    if not good:
        at = text.find("Fatal Python error")
        print(text[at:at + 6000] if at >= 0 else "\n".join(text.splitlines()[-25:]), flush=True)
    faulthandler.cancel_dump_traceback_later()
    shutil.rmtree(folder, ignore_errors=True)
    return good


if __name__ == "__main__":
    tree, isolation, repeats = os.path.abspath(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    results = [run(tree, isolation, case) for case in sys.argv[4:] for _ in range(repeats)]
    print(f"{sum(results)} of {len(results)} runs passed")
    sys.exit(isolation == "process" and not all(results))
