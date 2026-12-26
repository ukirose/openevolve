"""mutate.py PART PARTS: break one place, run the new tests, restore. Only on a GitHub runner, because broken code stops processes."""
import os, pathlib, subprocess, sys

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("Only on a GitHub runner.")
M, P = "openevolve/evaluation_process.py", "openevolve/process_parallel.py"
PLACES = [
    ("age of a child", M, "if _start_time(p) >= start]", "]"),
    ("reused number of a root", M, "return not process.is_running() and psutil.pid_exists(process.pid)", "return False"),
    ("link by group", M, "followers[os.getpgid(process.pid)].append(process)", "pass"),
    ("link by parent", M, "followers[process.ppid()].append(process)", "process.ppid()"),
    ("signal to the group", M, "if group in leaders and group != own_group and process.is_running():", "if False:"),
    ("own group is spared", M, "group != own_group and ", ""),
    ("caller is spared", M, "for process in members - caller:", "for process in members:"),
    ("wait after SIGTERM", M, "while any(map(_runs, members - caller)) and", "while False and"),
    ("a zombie does not run", M, "return process.is_running() and process.status() != psutil.STATUS_ZOMBIE", "return process.is_running()"),
    ("SIGTERM first", M, "send(signal.SIGTERM, members)", "send(signal.SIGKILL, members)"),
    ("survivors as roots", M, "members = _tree({*roots, *filter(_runs, members)})", "members = _tree(roots)"),
    ("SIGKILL at the end", M, 'send(getattr(signal, "SIGKILL", signal.SIGTERM), members)', "pass"),
    ("end with the worker", M, "    end_processes(psutil.Process())\n    if not", "    if not"),
    ("end at exit", M, "atexit.register(end_processes, psutil.Process())", "pass"),
    ("start time is kept", M, "self._root.create_time()  # is kept", "pass  # is kept"),
    ("end after a crash", M, "        end_processes(self._root)\n        reason", "        reason"),
    ("search for children", M, "self._members = _tree([self._root])", "self._members = {self._root}"),
    ("search again", M, "next_search = time.monotonic() + SEARCH_INTERVAL", "next_search = math.inf"),
    ("an unreadable process", M, "            with suppress(psutil.Error):\n                used +=", "            with suppress(KeyError):\n                used +="),
    ("name of the signal", M, "if code is not None and code < 0:", "if False:"),
    ("end with the pool", P, "end_processes(*workers)", "pass"),
    ("shut the pool down first", P, "        executor.shutdown(wait=False, cancel_futures=True)\n        workers = []", "        workers = []"),
]
part, parts = map(int, sys.argv[1:])
for number, (name, path, old, new) in enumerate(PLACES):
    if number % parts != part:
        continue
    file = pathlib.Path(path)
    source = file.read_text()
    if source.count(old) != 1:
        print(f"MISSING  {name}: {source.count(old)} places", flush=True)
        continue
    file.write_text(source.replace(old, new))
    try:
        run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "tests/test_evaluation_process.py"], capture_output=True, text=True, timeout=300)
        failed = [line for line in run.stdout.splitlines() if line.startswith(("FAILED", "SUBFAIL", "ERROR"))]
        print(f"{'noticed ' if run.returncode else 'SURVIVES'} {name}: {failed[0][:150] if failed else ''}", flush=True)
    except subprocess.TimeoutExpired:
        print(f"noticed  {name}: the tests hang", flush=True)
    finally:
        file.write_text(source)
