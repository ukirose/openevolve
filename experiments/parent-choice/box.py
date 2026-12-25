"""Runs the programs that the model writes, outside of awf, on the runner itself.

    box.py FOLDER systemd|plain [SECONDS]

Why outside: awf starts everything as the runner's own user with no-new-privileges, so inside there can be no second user.
OpenEvolve leaves a question FOLDER/ID.ask, {"code": ..., "call": name of the function}, and gets FOLDER/ID.answer.

systemd: each program is a unit of its own with a user that exists only for it, without network, home folders, sockets or
capabilities. When its main process ends or the time is up, systemd kills everything that it started.
plain: an ordinary process group. Only for tests with programs of our own.

A program can only say what its function returned. The score is computed elsewhere, so nothing it prints can be a score.
"""

import json
import os
import resource
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from settings import PROGRAM_SECONDS, child_env

MOST_BYTES = 2_000_000

CHILD = r"""
import json, os, sys, types
answer = os.dup(1); null = os.open(os.devnull, os.O_WRONLY); os.dup2(null, 1); os.dup2(null, 2)
def plain(x):
    if hasattr(x, "tolist"): return x.tolist()
    if isinstance(x, (list, tuple)): return [plain(i) for i in x]
    return x
module = types.ModuleType("program"); module.__file__ = "program.py"; sys.modules["program"] = module
try:
    exec(compile(sys.stdin.read(), "program.py", "exec"), module.__dict__)
    out = json.dumps({"returned": plain(getattr(module, sys.argv[1])())})
except Exception as e:
    out = json.dumps({"error": f"{type(e).__name__}: {e}"[:500]})
with os.fdopen(answer, "w") as f: f.write(out)
os._exit(0)
"""

UNIT = {
    "DynamicUser": "yes",
    "PrivateNetwork": "yes",
    # No sockets at all. systemd-run 255 refuses the value "none" here, so the filter below takes the calls away as well
    "RestrictAddressFamilies": "AF_UNIX",
    "ProtectHome": "yes",
    "ProtectSystem": "strict",
    "ProtectProc": "invisible",
    "ProtectKernelTunables": "yes",
    "ProtectKernelModules": "yes",
    "ProtectControlGroups": "yes",
    "PrivateTmp": "yes",
    "PrivateDevices": "yes",
    "PrivateIPC": "yes",
    "NoNewPrivileges": "yes",
    "CapabilityBoundingSet": "",
    "RestrictNamespaces": "yes",
    "RestrictSUIDSGID": "yes",
    "SystemCallFilter": ["@system-service", "~@network-io"],
    "SystemCallErrorNumber": "EPERM",
    "SystemCallArchitectures": "native",
    "InaccessiblePaths": "-/run/docker.sock -/run/dbus -/mnt",
    "WorkingDirectory": "/tmp",
    "LimitFSIZE": str(MOST_BYTES),
    "LimitCORE": "0",
    "MemoryMax": "2G",
    "MemorySwapMax": "0",
    "TasksMax": "64",
    "CPUQuota": "100%",
    "KillMode": "control-group",
    "TimeoutStopSec": "1",
}


def command(kind: str, name: str, call: str, seconds: float) -> list[str]:
    python = [os.path.realpath(sys.executable) if kind == "systemd" else sys.executable]
    python += ["-s", "-P", "-c", CHILD, call]
    if kind == "plain":
        return python
    env = {k: v for k, v in child_env().items() if k not in ("HOME", "TMPDIR")}
    properties = {**UNIT, "RuntimeMaxSec": str(seconds)}
    return (
        ["sudo", "-n", "systemd-run", "--quiet", "--pipe", "--wait", "--collect", f"--unit={name}"]
        + [f"--property={k}={v}" for k, vs in properties.items() for v in ([vs] if isinstance(vs, str) else vs)]
        + [f"--setenv={k}={v}" for k, v in env.items()]
        + ["--"]
        + python
    )


def run_program(kind: str, code: str, call: str, seconds: float) -> dict:
    name = f"box-{os.urandom(8).hex()}"
    limit = lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (MOST_BYTES, MOST_BYTES))
    with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as out:
        source.write(code.encode("utf-8", "replace"))
        source.seek(0)
        start = time.monotonic()
        process = subprocess.Popen(
            command(kind, name, call, seconds),
            stdin=source, stdout=out, stderr=subprocess.PIPE if kind == "systemd" else subprocess.DEVNULL,
            cwd=folder, env=child_env(), start_new_session=True,
            preexec_fn=limit if kind == "plain" else None,
        )  # fmt: skip
        stopped, noise = False, b""
        try:
            # systemd stops the unit itself. The longer wait here is for a systemd that does not answer.
            _, noise = process.communicate(timeout=seconds if kind == "plain" else seconds + 20)
        except subprocess.TimeoutExpired:
            stopped = True
        took = time.monotonic() - start
        if kind == "systemd":
            if stopped:
                subprocess.run(["sudo", "-n", "systemctl", "kill", "--signal=KILL", name], capture_output=True)
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        process.wait()
        out.seek(0)
        text = out.read(MOST_BYTES + 1).decode("utf-8", "replace")
    result = {"seconds": round(took, 3), "exit": process.returncode, "text": text}
    result["stopped"] = stopped or took >= seconds
    if (
        noise and not text
    ):  # the program's stderr is closed before it starts, so this comes from sudo, systemd or Python
        result["broken"] = noise.decode("utf-8", "replace")[-500:]
    return result


def answer(kind: str, path: Path, seconds: float) -> None:
    try:
        with open(path, opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW)) as f:
            question = json.loads(f.read())
        result = run_program(kind, str(question["code"]), str(question["call"]), seconds)
    except Exception as e:
        result = {"broken": f"{type(e).__name__}: {e}"[:500]}
    part = path.with_suffix(".part")
    with open(part, "x") as f:  # never through a file or a link that the sandbox has put there
        f.write(json.dumps(result))
    part.rename(path.with_suffix(".answer"))


def serve(folder: str, kind: str, seconds: float) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ready").write_text(kind)
    while not (folder / "stop").exists():
        for question in sorted(folder.glob("*.ask")):
            taken = question.with_suffix(".taken")
            question.rename(taken)
            threading.Thread(target=answer, args=(kind, taken, seconds)).start()
        time.sleep(0.02)


if __name__ == "__main__":
    serve(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else PROGRAM_SECONDS)
