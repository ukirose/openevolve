"""
Evaluation in a process that can be stopped from outside (evaluator.isolation: process)

A crash, an endless loop or too much memory then ends one evaluation, not the run. This is no
sandbox: a program still has the files, the network and the environment of the user.
"""

import asyncio
import atexit
import concurrent.futures
import faulthandler
import functools
import io
import json
import logging
import math
import multiprocessing as mp
import os
import pickle
import random
import signal
import subprocess
import sys
import threading
import time
import traceback
from contextlib import suppress
from dataclasses import replace
from multiprocessing.pool import RemoteTraceback
from multiprocessing.util import Finalize
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

import cloudpickle
import numpy as np

from openevolve.config import EvaluatorConfig
from openevolve.evaluation_result import EvaluationResult
from openevolve.evaluator import EvaluationProcessError, Evaluator

logger = logging.getLogger(__name__)

STAGES = ("evaluate", "evaluate_stage1", "evaluate_stage2", "evaluate_stage3")

# Seconds that ended processes get to clean up after SIGTERM, before SIGKILL
TERM_GRACE = 5.0
# Seconds between two looks at a running evaluation
LOOK_INTERVAL = 0.1


class _Process(NamedTuple):
    parent: int
    group: int
    memory_kb: int


def _processes(pids: Optional[Iterable[int]] = None) -> Dict[int, _Process]:
    """The given processes, or all of this machine, without those that have ended."""
    if sys.platform.startswith("linux"):
        page_kb = os.sysconf("SC_PAGE_SIZE") // 1024
        found = {}
        for pid in pids if pids is not None else filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{pid}/stat", "rb") as file:
                    # The name in parentheses may hold anything, even half a character
                    fields = file.read().rsplit(b")", 1)[1].split()
            except (FileNotFoundError, ProcessLookupError):
                continue
            if fields[0] not in b"ZX":
                found[int(pid)] = _Process(
                    int(fields[1]), int(fields[2]), int(fields[21]) * page_kb
                )
        return found

    selection = ["-A"] if pids is None else ["-p", ",".join(map(str, pids))]
    command = ["ps", *selection, "-o", "pid=,ppid=,pgid=,rss=,state="]
    output = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    rows = [line.split() for line in output.stdout.splitlines()]
    return {int(row[0]): _Process(*map(int, row[1:4])) for row in rows if row[4][0] != "Z"}


def _tree(roots: Iterable[int]) -> Dict[int, _Process]:
    """The roots, their process groups and all descendants of these."""
    table = _processes()
    members = {pid: p for pid, p in table.items() if pid in roots or p.group in roots}
    while True:
        children = {pid: p for pid, p in table.items() if p.parent in members}
        if children.keys() <= members.keys():
            return members
        members.update(children)


def end_processes(*roots: int) -> None:
    """End processes with their process groups and all their descendants.

    They get SIGTERM first, so that an evaluator can remove its containers or files. What
    still runs after TERM_GRACE seconds gets SIGKILL. The caller itself is spared.
    """

    def look(function: Callable, pids: Iterable[int]) -> Dict[int, _Process]:
        try:
            return {pid: p for pid, p in function(pids).items() if pid != os.getpid()}
        except OSError as e:
            logger.warning(f"Could not list the processes of an evaluation: {e}")
            return {}  # the signals still reach the process groups of the roots

    def send(signum: int, members: Dict[int, _Process]) -> None:
        groups = {*roots, *(process.group for process in members.values())} - {os.getpgrp()}
        for function, ids in ((os.kill, members), (os.killpg, groups)):
            for number in ids:
                with suppress(ProcessLookupError, PermissionError):
                    function(number, signum)

    members = look(_tree, roots)
    send(signal.SIGTERM, members)
    deadline = time.monotonic() + TERM_GRACE
    while members and time.monotonic() < deadline:
        time.sleep(0.02)
        members = look(_processes, members)
    send(signal.SIGKILL, look(_tree, (*roots, *members)))


def _plain(value: Any, unknown: Callable[[Any], Any]) -> Any:
    """Copy a value as plain Python data. unknown() replaces what has no such form."""
    if isinstance(value, (np.generic, np.ndarray)):
        value = value.tolist()
    if value is None or type(value) in (bool, int, float, str, bytes):
        return value
    if isinstance(value, dict):
        return {_plain(k, unknown): _plain(v, unknown) for k, v in value.items()}
    for kind in (list, tuple, set, frozenset):
        if isinstance(value, kind):
            return kind(_plain(item, unknown) for item in value)
    if isinstance(value, str):
        return str.__str__(value)
    for kind in (int, float, bytes):
        if isinstance(value, kind):
            return kind(value)
    return unknown(value)


def _plain_metrics(metrics: Any) -> Any:
    metrics = _plain(metrics, lambda value: value)
    try:
        json.dumps(metrics)  # as every checkpoint does
    except TypeError as e:
        raise EvaluationProcessError(f"Metrics cannot be saved: {e}", "unsupported_result")
    return metrics


def _run_stage(evaluator: Evaluator, stage: str, program_path: str) -> Tuple:
    if stage == "evaluate":
        function = functools.partial(evaluator.evaluate_function, **evaluator._evaluator_kwargs)
    else:
        function = evaluator._invoke_stage_callable(evaluator.evaluation_module, stage)
    result = function(program_path)
    if isinstance(result, EvaluationResult):
        return "result", _plain_metrics(result.metrics), _plain(result.artifacts, str)
    return "value", _plain_metrics(result)


def _failure(error: BaseException) -> Tuple:
    """The reply for an exception of the evaluator or the program."""
    if isinstance(error, (asyncio.TimeoutError, concurrent.futures.TimeoutError)):
        return ("timeout",)
    error_type, retry = type(error).__name__, True
    if isinstance(error, EvaluationProcessError):
        error_type, retry = error.error_type, error.retry
    # str(SystemExit(1)) is "1" and str(KeyboardInterrupt()) is empty
    message = str(error) if isinstance(error, Exception) else f"Evaluation raised {error!r}"
    return "raised", error_type, message, traceback.format_exc(), retry


def _end_with_worker() -> None:
    mp.parent_process().join()
    end_processes(os.getpid())
    os.killpg(0, signal.SIGKILL)


def _serve(connection: Any, start: bytes, random_state: Tuple, numpy_state: Tuple) -> None:
    """Load the evaluator, then answer one request after another."""
    os.setsid()
    this_process = os.getpid()
    # Runs after the atexit functions of the evaluator, which are registered later
    atexit.register(end_processes, this_process)
    random.setstate(random_state)
    np.random.set_state(numpy_state)
    threading.Thread(target=_end_with_worker, daemon=True).start()
    # Its warnings would appear twice, because the worker's Evaluator logs them too
    logging.getLogger("openevolve.evaluator").disabled = True

    def answer(function: Callable, *args: Any) -> None:
        try:
            reply = function(*args)
        except BaseException as e:
            reply = _failure(e)
        if os.getpid() != this_process:
            os._exit(0)  # a child that the program forked came back out of evaluate()
        signal.setitimer(signal.ITIMER_REAL, 0)  # an alarm must not hit the next program
        for stream in (sys.stdout, sys.stderr):
            with suppress(Exception):
                stream.flush()
        connection.send_bytes(pickle.dumps(reply, protocol=5))

    evaluator = None

    def load() -> Tuple:
        nonlocal evaluator
        config, evaluation_file = cloudpickle.loads(start)
        evaluator = Evaluator(replace(config, isolation="none"), evaluation_file)
        return "value", [name for name in STAGES if hasattr(evaluator.evaluation_module, name)]

    answer(load)
    while evaluator is not None:
        try:
            stage, program_path, timeout = connection.recv()
        except EOFError:
            return
        # Only this can end a program that holds the GIL after its worker was killed. It writes to
        # file descriptor 2, because the evaluator may have replaced sys.stderr
        faulthandler.dump_traceback_later(timeout + TERM_GRACE, exit=True, file=2)
        answer(_run_stage, evaluator, stage, program_path)
        faulthandler.cancel_dump_traceback_later()


class _PlainUnpickler(pickle.Unpickler):
    """Reads plain data only: a program shares its process with the sender of the reply."""

    def find_class(self, module: str, name: str) -> Any:
        raise pickle.UnpicklingError(f"{module}.{name} is not plain data")


def _result(reply: Tuple) -> Any:
    """What evaluate() returned or raised."""
    kind, *content = reply
    if kind == "timeout":
        raise asyncio.TimeoutError()
    if kind == "raised":
        error_type, message, trace, retry = content
        remote = RemoteTraceback(f'\n"""\n{trace}"""')
        raise EvaluationProcessError(message, error_type, retry) from remote
    return EvaluationResult(*content) if kind == "result" else content[0]


def _wait_for_exit_code(process: Any) -> Optional[int]:
    """Wait up to TERM_GRACE seconds. A forked child of the program can block join() longer."""
    deadline = time.monotonic() + TERM_GRACE
    while process.exitcode is None and time.monotonic() < deadline:
        time.sleep(0.01)
    return process.exitcode


def _stop(process: Any, connection: Any, idle: threading.Event) -> None:
    if idle.is_set():
        connection.close()  # it then ends by itself and runs atexit functions
        _wait_for_exit_code(process)
    if process.exitcode is not None:
        return  # its number may already belong to another process
    end_processes(process.pid)
    if _wait_for_exit_code(process) is None:
        logger.warning(f"Evaluation process {process.pid} did not exit")


class _EvaluationProcess:
    """One process, which evaluates one program after another"""

    def __init__(self, start: bytes, memory_limit_mb: Optional[int], generation: int):
        self.generation = generation
        self.used = False
        self._memory_limit_mb = memory_limit_mb
        self._members: Dict[int, _Process] = {}
        context = mp.get_context("spawn")
        self._connection, theirs = context.Pipe()
        self.handle = context.Process(
            target=_serve,
            args=(theirs, start, random.getstate(), np.random.get_state()),
            name="openevolve-evaluation",
        )
        self.handle.start()
        theirs.close()
        self._idle = threading.Event()  # set while the process waits for a request
        # Runs once: when called, when this object is dropped, or when the worker exits
        stop_arguments = (self.handle, self._connection, self._idle)
        self.stop = Finalize(self, _stop, stop_arguments, exitpriority=100)

    def request(self, stage: str, program_path: str, timeout: float) -> Tuple:
        self.used = True
        self._idle.clear()
        with suppress(OSError):  # receive() finds out how the process ended
            self._connection.send((stage, program_path, timeout))
        return self.receive(timeout)

    def receive(self, timeout: Optional[float] = None) -> Tuple:
        """Wait for a complete reply. Raises if the time, the process or its memory ends first."""
        deadline = math.inf if timeout is None else time.monotonic() + timeout
        looks = 0
        while True:
            wait = min(LOOK_INTERVAL, deadline - time.monotonic())
            if wait <= 0:
                raise asyncio.TimeoutError()
            try:
                if self._connection.poll(wait):
                    reply = io.BytesIO(self._connection.recv_bytes())
                    self._idle.set()
                    return _PlainUnpickler(reply).load()
                ended = self.handle.exitcode is not None and not self._connection.poll(0)
            except (EOFError, OSError):  # OSError: reset, or closed by stop()
                ended = True
            if ended and not self.stop.still_active():
                raise EvaluationProcessError("The evaluator was closed", "closed")
            if ended:
                raise self._crash()
            if self._memory_limit_mb is not None:
                self._check_memory(find_new=looks % 10 == 0)
                looks += 1

    def _crash(self) -> EvaluationProcessError:
        """End what the ended process has left behind and describe how it ended."""
        code = _wait_for_exit_code(self.handle)
        end_processes(self.handle.pid)
        reason = f"exit code {code}"
        with suppress(TypeError, ValueError):  # not a signal, or one without a name
            reason = signal.Signals(-code).name
        return EvaluationProcessError(f"The evaluation process ended with {reason}", "crash")

    def _check_memory(self, find_new: bool) -> None:
        """Compare the resident memory of the process and its descendants with the limit."""
        try:
            self._members = _tree([self.handle.pid]) if find_new else _processes(self._members)
        except OSError:
            return
        used = sum(process.memory_kb for process in self._members.values()) / 1024
        if used > self._memory_limit_mb:
            raise EvaluationProcessError(
                f"The evaluation used {used:.0f} MB, memory_limit_mb is {self._memory_limit_mb}",
                "memory_limit",
            )


class EvaluationProcesses:
    """The evaluation processes of one Evaluator

    Every call has a process of its own while it runs. A process is kept for the next call
    only after its complete reply was read. Otherwise it is stopped, because a late reply
    would be taken for the result of the next program.
    """

    def __init__(self, config: EvaluatorConfig, evaluation_file: str):
        if sys.platform == "win32":
            raise ValueError("evaluator.isolation 'process' does not work on Windows")
        self._config = config
        self._start_arguments = cloudpickle.dumps((config, evaluation_file))
        self._lock = threading.Lock()
        self._running: Set[_EvaluationProcess] = set()
        self._idle: List[_EvaluationProcess] = []
        # Goes up when the processes started so far shall take no more programs
        self._generation = 0

    def load(self) -> List[str]:
        """Read the evaluator file (again) and return the names of its functions."""
        for process in self._retire():
            process.stop()
        process, functions = self._start()
        self._keep(process)
        return functions

    def call(self, stage: str, program_path: str) -> Any:
        """Run one function of the evaluator file on a program.

        Raises:
            asyncio.TimeoutError: After config.timeout seconds
            EvaluationProcessError: If the function raised, or if its process ended
        """
        start = time.monotonic()
        process = self._take_idle() or self._start()[0]
        used = process.used
        try:
            return self._run(process, stage, program_path, self._config.timeout)
        except EvaluationProcessError as e:
            # Memory or a thread that earlier programs left behind can end a used process.
            # Only the end of a fresh one counts against the program.
            if not used or e.error_type not in ("crash", "memory_limit"):
                raise
            error = e
        logger.info(f"{error}. Evaluating the program again in a fresh process")
        remaining = self._config.timeout - (time.monotonic() - start)
        try:
            return self._run(self._start()[0], stage, program_path, remaining)
        except asyncio.TimeoutError:
            raise error

    def close(self) -> None:
        """Stop all processes. A later call starts a new one."""
        for process in self._retire() + list(self._running):
            process.stop()

    def _retire(self) -> List[_EvaluationProcess]:
        with self._lock:
            self._generation += 1
            idle, self._idle = self._idle, []
            return idle

    def _take_idle(self) -> Optional[_EvaluationProcess]:
        with self._lock:
            while self._idle:
                process = self._idle.pop()
                if process.handle.exitcode is None:
                    self._running.add(process)
                    return process
        return None

    def _start(self) -> Tuple[_EvaluationProcess, List[str]]:
        with self._lock:
            process = _EvaluationProcess(
                self._start_arguments, self._config.memory_limit_mb, self._generation
            )
            self._running.add(process)
        try:
            return process, _result(process.receive())
        except BaseException:
            self._discard(process)
            raise

    def _run(
        self, process: _EvaluationProcess, stage: str, program_path: str, timeout: float
    ) -> Any:
        try:
            reply = process.request(stage, program_path, timeout)
        except BaseException:
            self._discard(process)
            raise
        self._keep(process)
        return _result(reply)

    def _keep(self, process: _EvaluationProcess) -> None:
        with self._lock:
            if process.generation == self._generation:
                self._running.discard(process)
                self._idle.append(process)
                return
        self._discard(process)

    def _discard(self, process: _EvaluationProcess) -> None:
        process.stop()
        with self._lock:
            self._running.discard(process)
