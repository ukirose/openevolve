"""Tests for the findings of the review by reading. Written, not run. For a GitHub runner only.

    python -m pytest -q -s test_review.py

No test here sends a signal through end_processes(): the two functions that send are replaced by
recorders. The processes that a test starts end by themselves when their stdin closes.
"""

import os
import subprocess
import sys
import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch

if os.environ.get("GITHUB_ACTIONS") != "true":
    raise unittest.SkipTest("Only for a GitHub runner")

import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor
from multiprocessing.util import Finalize

import psutil

from openevolve.evaluation_process import _tree, end_processes
from openevolve.process_parallel import _terminate_process_pool

WINDOWS = sys.platform == "win32"

# Prints its number, then starts one child for each line that it reads
PROGRAM = """
import os, subprocess, sys
print(os.getpid(), flush=True)
kept = []
for _ in sys.stdin:
    command = [sys.executable, "-c", "import sys; sys.stdin.read()"]
    kept.append(subprocess.Popen(command, stdin=subprocess.PIPE))
    print(kept[-1].pid, flush=True)
"""


class Started:
    def __init__(self, test, **options):
        self.process = subprocess.Popen(
            [sys.executable, "-c", PROGRAM],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            **options,
        )
        test.addCleanup(self.process.communicate)
        self.pid = int(self.process.stdout.readline())
        time.sleep(0.05)  # start times on Linux have steps of 0.01 s

    def child(self):
        self.process.stdin.write("\n")
        self.process.stdin.flush()
        pid = int(self.process.stdout.readline())
        time.sleep(0.05)
        return pid


@contextmanager
def parents(changed):
    """Report other parents, as Windows does after the number of an ended parent is used again."""
    ppid, ppid_map = psutil.Process.ppid, psutil._ppid_map

    def changed_ppid(self):
        return changed[self.pid] if self.pid in changed else ppid(self)

    with patch.object(psutil.Process, "ppid", changed_ppid):
        with patch.object(psutil, "_ppid_map", lambda: {**ppid_map(), **changed}):
            yield


@contextmanager
def recorded():
    """Record signals instead of sending them."""
    processes, groups = [], []

    def send_signal(self, signum):
        self._raise_if_pid_reused()  # as the real one does
        processes.append(self.pid)

    with patch.object(psutil.Process, "send_signal", send_signal):
        with patch("os.killpg", lambda group, signum: groups.append(group), create=True):
            with patch("openevolve.evaluation_process.TERM_GRACE", 0.1):
                yield processes, groups


def found_from(root):
    return {process.pid for process in _tree([psutil.Process(root.pid)])}


@unittest.skipUnless(WINDOWS, "only Windows keeps the number of an ended parent")
class TestReusedParentNumbers(unittest.TestCase):
    """Finding 1. Both fail on 2204e3d if the finding is right."""

    def test_root_got_the_number_of_an_ended_launcher(self):
        # explorer.exe: its parent userinit.exe has ended, and the root now has that number
        explorer = Started(self)
        root = Started(self)
        own = root.child()
        opened_later = explorer.child()  # a program that the user opens during the run
        with parents({explorer.pid: root.pid}):
            found = found_from(root)
        self.assertLessEqual({root.pid, own}, found)
        self.assertNotIn(explorer.pid, found)
        self.assertNotIn(opened_later, found)

    def test_child_got_the_number_of_an_ended_launcher(self):
        # A launcher started an application during the run and ended. A child has its number now
        root = Started(self)
        application = Started(self)
        own = root.child()
        opened_later = application.child()
        with parents({application.pid: own}):
            found = found_from(root)
        self.assertLessEqual({root.pid, own}, found)
        self.assertNotIn(application.pid, found)
        self.assertNotIn(opened_later, found)


class TestSignals(unittest.TestCase):
    def test_only_the_family_of_a_root_gets_signals(self):
        """The one safety fact, for a root that leads no group, as a worker. Expected to pass."""
        older = Started(self)
        root = Started(self)
        own = root.child()
        newer = Started(self)
        newer_child = newer.child()
        with recorded() as (processes, groups):
            end_processes(psutil.Process(root.pid))
        self.assertEqual(set(processes), {root.pid, own})
        self.assertLessEqual(set(groups), {root.pid, own})
        self.assertTrue({older.pid, newer.pid, newer_child}.isdisjoint(processes))

    def test_a_caller_that_is_a_root_spares_itself(self):
        """Expected to pass."""
        child = Started(self)
        with recorded() as (processes, groups):
            end_processes(psutil.Process())
        self.assertIn(child.pid, processes)
        spared = {0, 1, os.getpid(), os.getppid()}
        self.assertTrue(spared.isdisjoint(processes))
        if not WINDOWS:
            self.assertTrue({*spared, os.getpgrp()}.isdisjoint(groups))

    @unittest.skipIf(WINDOWS, "Windows has no process groups")
    def test_the_number_of_an_ended_root_was_used_again(self):
        """Finding 4. Fails on 2204e3d if the finding is right."""
        stranger = Started(self, start_new_session=True)
        root = psutil.Process(stranger.pid)
        root._create_time = root.create_time() - 5  # as if an ended root had this number before
        root._ident = (root.pid, 1.0)
        self.assertFalse(root.is_running())
        with recorded() as (processes, groups):
            end_processes(root)
        self.assertEqual((processes, groups), ([], []))

    def test_unreadable_processes_do_not_stop_the_end(self):
        """Finding 5: psutil before 7.1 on Linux with /proc mounted hidepid=1."""
        root = Started(self)
        with patch.object(psutil.Process, "children", side_effect=PermissionError):
            with recorded() as (processes, _):
                end_processes(psutil.Process(root.pid))
        self.assertIn(root.pid, processes)


def _task_of_a_worker_that_ends_slowly():
    Finalize(None, time.sleep, (1.0,), exitpriority=100)
    return os.getpid()


@unittest.skipIf(sys.version_info < (3, 11), "max_tasks_per_child needs Python 3.11")
class TestPool(unittest.TestCase):
    def test_no_worker_starts_while_the_pool_stops(self):
        """Finding 2. Fails on 2204e3d if the finding is right."""
        executor = ProcessPoolExecutor(
            max_workers=2, max_tasks_per_child=1, mp_context=mp.get_context("spawn")
        )
        ended = executor.submit(_task_of_a_worker_that_ends_slowly).result(timeout=60)
        workers = executor._processes  # the pool goes on using this dict
        manager = executor._executor_manager_thread
        deadline = time.monotonic() + 10
        while ended in workers and time.monotonic() < deadline:
            time.sleep(0.01)
        before = set(workers)
        with patch(
            "openevolve.evaluation_process.end_processes", lambda *roots: time.sleep(4)
        ):  # as long as a child that cleans up after SIGTERM
            _terminate_process_pool(executor, with_children=True)
        started = {pid: worker for pid, worker in dict(workers).items() if pid not in before}
        for worker in started.values():
            worker.kill()  # a worker of this test, by its own handle
        manager.join(timeout=20)
        self.assertEqual(set(started), set())
        self.assertFalse(manager.is_alive())


class TestCost(unittest.TestCase):
    def test_print_the_time_of_a_search(self):
        """Finding 6. A number to read, no limit. The first search of a process has no cache."""
        script = """
import time, psutil
from openevolve.evaluation_process import _tree
for name in ("first", "second"):
    begin = time.perf_counter()
    _tree([psutil.Process()])
    took = time.perf_counter() - begin
    print(f"{name} search {took * 1000:.0f} ms, {len(psutil.pids())} processes")
"""
        run = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        print("\n" + run.stdout)


if __name__ == "__main__":
    unittest.main()
